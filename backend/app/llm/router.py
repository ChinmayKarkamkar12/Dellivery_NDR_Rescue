"""Routes one LLM request across keys and providers, inside a time budget.

Order: every usable key of the first provider (round robin), then the next provider's. When
nothing answers in time the result has no value, and the caller falls back to rules. The
router never raises for a provider failure: a silent agent is worse than a simpler one.
"""

import asyncio
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.logging import get_logger
from app.llm.pool import DISABLED_FOR_S, KeyPool, KeyState
from app.llm.providers import Provider
from app.llm.types import CallRecord, CallStatus, Message, PoolKey, ProviderError, Role

log = get_logger(__name__)

# Errors that say nothing about the key: worth one more try elsewhere, but no more.
_TRANSIENT = {CallStatus.SERVER_ERROR, CallStatus.TIMEOUT, CallStatus.BAD_REQUEST}

REPAIR_PROMPT = (
    "Your last reply did not match the required JSON schema. Problems: {problems}. "
    "Reply again with only the corrected JSON object."
)


class _Step(Enum):
    NEXT = "next"  # try the next key
    GIVE_UP = "give_up"  # stop and fall back to rules


@dataclass(frozen=True)
class RouterConfig:
    attempt_timeout_s: float = 2.5
    turn_budget_s: float = 6.0
    # Don't start an attempt that has less time than this: it would only waste a call.
    min_attempt_s: float = 0.5
    transient_retries: int = 1


@dataclass(frozen=True)
class Completion[T: BaseModel]:
    value: T | None  # None: nothing answered in time, use the rules fallback
    calls: tuple[CallRecord, ...]  # every attempt, for `llm_calls`
    latency_ms: int

    @property
    def served_by(self) -> CallRecord | None:
        return self.calls[-1] if self.value is not None else None


def json_schema_for(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON schema with references inlined and titles removed.

    Not every provider resolves `$ref`, and titles only cost tokens.
    """
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def inline(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return inline(definitions[node["$ref"].rsplit("/", 1)[-1]])
            return {k: inline(v) for k, v in node.items() if k not in ("title", "default")}
        if isinstance(node, list):
            return [inline(item) for item in node]
        return node

    result: dict[str, Any] = inline(schema)
    return result


def _problems(error: ValidationError) -> str:
    # Field locations and messages only: the input is customer text and stays out.
    parts = []
    for item in error.errors(include_input=False, include_url=False, include_context=False):
        location = ".".join(str(part) for part in item["loc"]) or "reply"
        parts.append(f"{location}: {item['msg']}")
    return "; ".join(parts[:5])


class LlmRouter:
    def __init__(
        self,
        providers: Sequence[Provider],
        pool: KeyPool,
        config: RouterConfig | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._providers = list(providers)
        self._pool = pool
        self._config = config or RouterConfig()
        self._monotonic = monotonic
        self._now = now

    async def complete[T: BaseModel](
        self,
        system: str,
        messages: Sequence[Message],
        schema: type[T],
        *,
        conversation_id: uuid.UUID | None = None,
    ) -> Completion[T]:
        started = self._monotonic()
        call = _Call(self, system, list(messages), schema, conversation_id, started)
        value = await call.run()
        latency_ms = round((self._monotonic() - started) * 1000)
        if value is None:
            log.warning(
                "llm_fallback",
                request_id=str(call.request_id),
                conversation_id=str(conversation_id) if conversation_id else None,
                attempts=len(call.records),
                latency_ms=latency_ms,
            )
        return Completion(value=value, calls=tuple(call.records), latency_ms=latency_ms)


class _Call[T: BaseModel]:
    """The state of one `complete()`: its deadline, retries left and attempt records."""

    def __init__(
        self,
        router: LlmRouter,
        system: str,
        messages: list[Message],
        schema: type[T],
        conversation_id: uuid.UUID | None,
        started: float,
    ) -> None:
        self.router = router
        self.config = router._config
        self.system = system
        self.messages = messages
        self.schema = schema
        self.json_schema = json_schema_for(schema)
        self.conversation_id = conversation_id
        self.deadline = started + self.config.turn_budget_s
        self.transient_left = self.config.transient_retries
        self.request_id = uuid.uuid4()
        self.records: list[CallRecord] = []

    def _time_left(self) -> float:
        return self.deadline - self.router._monotonic()

    async def run(self) -> T | None:
        for provider in self.router._providers:
            for key in await self.router._pool.available(provider.name):
                if self._time_left() < self.config.min_attempt_s:
                    return None
                outcome = await self._try_key(provider, key)
                if outcome is _Step.GIVE_UP:
                    return None
                if not isinstance(outcome, _Step):
                    return outcome
        return None

    async def _try_key(self, provider: Provider, key: PoolKey) -> T | _Step:
        messages = self.messages
        for repair in (False, True):
            try:
                text = await self._attempt(provider, key, messages)
            except ProviderError as error:
                return await self._handle_error(provider, key, error)
            try:
                value = self.schema.model_validate_json(text)
            except ValidationError as error:
                self._relabel_last(CallStatus.INVALID_OUTPUT)
                problems = _problems(error)
                log.warning(
                    "llm_invalid_output",
                    request_id=str(self.request_id),
                    provider=provider.name,
                    key_id=key.key_id,
                    problems=problems,
                    repair=repair,
                )
                if repair or self._time_left() < self.config.min_attempt_s:
                    break
                messages = [
                    *self.messages,
                    Message(Role.ASSISTANT, text),
                    Message(Role.USER, REPAIR_PROMPT.format(problems=problems)),
                ]
                continue
            return value
        # A model that can't produce valid JSON twice gets the same treatment as an outage.
        return self._spend_transient()

    async def _attempt(self, provider: Provider, key: PoolKey, messages: list[Message]) -> str:
        timeout = min(self.config.attempt_timeout_s, self._time_left())
        started = self.router._monotonic()
        try:
            async with asyncio.timeout(timeout):
                reply = await provider.complete(
                    key.secret.get_secret_value(), self.system, messages, self.json_schema, timeout
                )
        except TimeoutError:
            self._record(provider, key, provider.model, CallStatus.TIMEOUT, started)
            raise ProviderError(CallStatus.TIMEOUT, f"no answer in {timeout:.1f} s") from None
        except ProviderError as error:
            self._record(provider, key, provider.model, error.status, started)
            raise
        self._record(
            provider,
            key,
            reply.model,
            CallStatus.OK,
            started,
            reply.input_tokens,
            reply.output_tokens,
        )
        return reply.text

    async def _handle_error(self, provider: Provider, key: PoolKey, error: ProviderError) -> _Step:
        status = error.status
        log.warning(
            "llm_attempt_failed",
            request_id=str(self.request_id),
            provider=provider.name,
            key_id=key.key_id,
            status=status.value,
            detail=error.detail,
        )
        pool = self.router._pool
        if status is CallStatus.RATE_LIMITED:
            await pool.mark(key, KeyState.COOLING, error.retry_after_s or 30)
        elif status is CallStatus.QUOTA_EXHAUSTED:
            now = self.router._now()
            reset = provider.quota_resets_at(now)
            await pool.mark(key, KeyState.EXHAUSTED, (reset - now).total_seconds())
        elif status is CallStatus.AUTH_FAILED:
            await pool.mark(key, KeyState.DISABLED, DISABLED_FOR_S)
            # The alert: ERROR level, and the console reads the disabled state from the pool.
            log.error("llm_key_disabled", provider=provider.name, key_id=key.key_id)
        elif status in _TRANSIENT:
            return self._spend_transient()
        return _Step.NEXT

    def _spend_transient(self) -> _Step:
        if self.transient_left <= 0:
            return _Step.GIVE_UP
        self.transient_left -= 1
        return _Step.NEXT

    def _record(
        self,
        provider: Provider,
        key: PoolKey,
        model: str,
        status: CallStatus,
        started: float,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        self.records.append(
            CallRecord(
                request_id=self.request_id,
                attempt=len(self.records) + 1,
                conversation_id=self.conversation_id,
                provider=provider.name,
                model=model,
                key_id=key.key_id,
                status=status,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=provider.price.cost(input_tokens, output_tokens),
                latency_ms=round((self.router._monotonic() - started) * 1000),
            )
        )

    def _relabel_last(self, status: CallStatus) -> None:
        self.records[-1] = replace(self.records[-1], status=status)
