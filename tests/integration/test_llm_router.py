"""Router failover against real Redis, with scripted providers (no real LLM is called)."""

import json
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import configure_logging
from app.core.settings import LogLevel
from app.db.models import LlmCall
from app.db.repositories import LlmCallRepository
from app.llm.pool import KeyPool, KeyState, pool_keys
from app.llm.providers import GeminiProvider, OpenRouterProvider, Provider
from app.llm.router import REPAIR_PROMPT, LlmRouter, RouterConfig
from app.llm.types import CallStatus, Message, PoolKey, Price, ProviderError, Role
from tests.llm_fakes import OK, Hang, ScriptedProvider, Step

FAST = RouterConfig(attempt_timeout_s=1.0, turn_budget_s=2.0, min_attempt_s=0.1)
NOW = datetime(2026, 12, 23, 7, 0, tzinfo=UTC)  # 23:00 Pacific: Gemini's quota resets in 1 h


class Answer(BaseModel):
    answer: str


def by_key(*pairs: tuple[PoolKey, Sequence[Step]]) -> dict[str, Sequence[Step]]:
    return {key.secret.get_secret_value(): steps for key, steps in pairs}


def rate_limited(seconds: float = 12) -> ProviderError:
    return ProviderError(CallStatus.RATE_LIMITED, "http 429", seconds)


def failure(status: CallStatus) -> ProviderError:
    return ProviderError(status, f"test {status}")


class Setup:
    """Unique provider names and keys per test, because Redis state outlives a test."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self.tag = uuid.uuid4().hex[:8]
        self.gemini = f"gemini-{self.tag}"
        self.openrouter = f"openrouter-{self.tag}"

    def keys(self, provider: str, count: int) -> list[PoolKey]:
        return pool_keys(provider, [f"{provider}-key-{i}" for i in range(count)])

    def router(
        self, providers: Sequence[ScriptedProvider], keys: Sequence[PoolKey], config: RouterConfig
    ) -> tuple[LlmRouter, KeyPool]:
        pool = KeyPool(self.redis, keys)
        return LlmRouter(providers, pool, config, now=lambda: NOW), pool


async def state(pool: KeyPool, key: PoolKey) -> tuple[KeyState, float | None]:
    health = {h.key_id: h for h in await pool.health()}[key.key_id]
    return health.state, health.seconds_left


async def ask(router: LlmRouter) -> Any:
    return await router.complete("sys", [Message(Role.USER, "hi")], Answer)


# Failover


async def test_a_rate_limited_key_cools_and_the_next_key_serves(redis: Redis) -> None:
    s = Setup(redis)
    k1, k2 = s.keys(s.gemini, 2)
    provider = ScriptedProvider(s.gemini, by_key((k1, [rate_limited(12)]), (k2, [OK])))
    router, pool = s.router([provider], [k1, k2], FAST)

    completion = await ask(router)

    assert completion.value == Answer(answer="yes")
    assert [c.status for c in completion.calls] == [CallStatus.RATE_LIMITED, CallStatus.OK]
    assert completion.served_by.key_id == k2.key_id
    cooling, left = await state(pool, k1)
    assert cooling is KeyState.COOLING
    assert left is not None and 11 < left <= 12
    # Every process now skips the cooling key.
    assert [k.key_id for k in await pool.available(s.gemini)] == [k2.key_id]


async def test_all_gemini_keys_exhausted_so_openrouter_serves(redis: Redis) -> None:
    s = Setup(redis)
    gemini_keys = s.keys(s.gemini, 2)
    (backup,) = s.keys(s.openrouter, 1)
    exhausted = failure(CallStatus.QUOTA_EXHAUSTED)
    steps: list[Step] = [exhausted]
    gemini = ScriptedProvider(s.gemini, by_key(*((k, steps) for k in gemini_keys)))
    reset = datetime(2026, 12, 23, 8, 0, tzinfo=UTC)
    gemini.quota_resets_at = lambda now: reset  # type: ignore[method-assign]
    openrouter = ScriptedProvider(s.openrouter, {backup.secret.get_secret_value(): [OK]})
    router, pool = s.router([gemini, openrouter], [*gemini_keys, backup], FAST)

    completion = await ask(router)

    assert completion.value is not None
    assert completion.served_by.provider == s.openrouter
    assert [c.status for c in completion.calls] == [
        CallStatus.QUOTA_EXHAUSTED,
        CallStatus.QUOTA_EXHAUSTED,
        CallStatus.OK,
    ]
    for key in gemini_keys:
        key_state, left = await state(pool, key)
        assert key_state is KeyState.EXHAUSTED
        assert left is not None and 3590 < left <= 3600  # until the reset, an hour away

    # The next request goes straight to OpenRouter.
    again = await ask(router)
    assert [c.provider for c in again.calls] == [s.openrouter]


async def test_everything_down_falls_back_to_rules_within_six_seconds(redis: Redis) -> None:
    """Real budgets: 2.5 s per attempt, 6 s per turn."""
    s = Setup(redis)
    keys = [*s.keys(s.gemini, 2), *s.keys(s.openrouter, 1)]
    hanging = {k.secret.get_secret_value(): [Hang(30)] for k in keys}
    gemini = ScriptedProvider(s.gemini, hanging)
    openrouter = ScriptedProvider(s.openrouter, hanging)
    router, _ = s.router([gemini, openrouter], keys, RouterConfig())

    started = time.monotonic()
    completion = await ask(router)
    elapsed = time.monotonic() - started

    assert completion.value is None
    assert elapsed < 6.0
    # Two attempts of 2.5 s each: the first, then the one retry on the next key.
    assert [c.status for c in completion.calls] == [CallStatus.TIMEOUT, CallStatus.TIMEOUT]
    assert [c.provider for c in completion.calls] == [s.gemini, s.gemini]
    for call in completion.calls:
        assert 2400 <= call.latency_ms <= 2800


async def test_the_last_attempt_gets_only_the_time_left(redis: Redis) -> None:
    s = Setup(redis)
    keys = s.keys(s.gemini, 2)
    provider = ScriptedProvider(s.gemini, by_key(*((k, [Hang(30)]) for k in keys)))
    config = RouterConfig(attempt_timeout_s=4.0, turn_budget_s=6.0, min_attempt_s=0.5)
    router, _ = s.router([provider], keys, config)

    completion = await ask(router)

    assert completion.value is None
    assert 3900 <= completion.calls[0].latency_ms <= 4300
    assert 1800 <= completion.calls[1].latency_ms <= 2300  # 6 s budget minus the first 4 s


async def test_server_errors_get_one_retry_on_the_next_key_only(redis: Redis) -> None:
    s = Setup(redis)
    keys = s.keys(s.gemini, 3)
    provider = ScriptedProvider(
        s.gemini, {k.secret.get_secret_value(): [failure(CallStatus.SERVER_ERROR)] for k in keys}
    )
    router, pool = s.router([provider], keys, FAST)

    completion = await ask(router)

    assert completion.value is None
    assert provider.keys_called() == [k.secret.get_secret_value() for k in keys[:2]]
    # A server error says nothing about the key, so it stays healthy.
    assert all(h.state is KeyState.HEALTHY for h in await pool.health())


async def test_rate_limits_do_not_use_up_the_retry(redis: Redis) -> None:
    s = Setup(redis)
    k1, k2, k3 = s.keys(s.gemini, 3)
    provider = ScriptedProvider(
        s.gemini,
        {
            k1.secret.get_secret_value(): [rate_limited()],
            k2.secret.get_secret_value(): [failure(CallStatus.TIMEOUT)],
            k3.secret.get_secret_value(): [OK],
        },
    )
    router, _ = s.router([provider], [k1, k2, k3], FAST)

    completion = await ask(router)

    assert completion.value is not None
    assert completion.served_by.key_id == k3.key_id


async def test_an_auth_failure_disables_the_key_and_raises_an_alert(
    redis: Redis, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(LogLevel.INFO)
    s = Setup(redis)
    k1, k2 = s.keys(s.gemini, 2)
    auth_failed = failure(CallStatus.AUTH_FAILED)
    provider = ScriptedProvider(s.gemini, by_key((k1, [auth_failed]), (k2, [OK])))
    router, pool = s.router([provider], [k1, k2], FAST)

    completion = await ask(router)

    assert completion.served_by.key_id == k2.key_id
    disabled, left = await state(pool, k1)
    assert disabled is KeyState.DISABLED
    assert left is not None and left > 23 * 3600
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    alerts = [e for e in events if e["event"] == "llm_key_disabled"]
    assert alerts == [alerts[0]]
    assert (alerts[0]["level"], alerts[0]["key_id"]) == ("error", k1.key_id)


# Output validation


async def test_invalid_json_is_repaired_once(redis: Redis) -> None:
    s = Setup(redis)
    (key,) = s.keys(s.gemini, 1)
    provider = ScriptedProvider(s.gemini, {key.secret.get_secret_value(): ['{"answer": 3', OK]})
    router, _ = s.router([provider], [key], FAST)

    completion = await ask(router)

    assert completion.value == Answer(answer="yes")
    assert [c.status for c in completion.calls] == [CallStatus.INVALID_OUTPUT, CallStatus.OK]
    _, repair_messages = provider.calls[1]
    assert [m.role for m in repair_messages] == [Role.USER, Role.ASSISTANT, Role.USER]
    assert repair_messages[1].text == '{"answer": 3'
    assert repair_messages[2].text.startswith(REPAIR_PROMPT.split("{")[0])


async def test_a_wrong_value_is_repaired_without_echoing_it(redis: Redis) -> None:
    s = Setup(redis)
    (key,) = s.keys(s.gemini, 1)
    provider = ScriptedProvider(
        s.gemini, {key.secret.get_secret_value(): ['{"answer": ["Flat 9, secret street"]}', OK]}
    )
    router, _ = s.router([provider], [key], FAST)

    completion = await ask(router)

    assert completion.value is not None
    repair = provider.calls[1][1][2].text
    assert "answer" in repair
    assert "secret street" not in repair  # the problem list holds no input values


async def test_two_invalid_answers_move_on_to_the_next_key(redis: Redis) -> None:
    s = Setup(redis)
    k1, k2 = s.keys(s.gemini, 2)
    provider = ScriptedProvider(s.gemini, by_key((k1, ["nope"]), (k2, [OK])))
    router, _ = s.router([provider], [k1, k2], FAST)

    completion = await ask(router)

    assert [c.status for c in completion.calls] == [
        CallStatus.INVALID_OUTPUT,
        CallStatus.INVALID_OUTPUT,
        CallStatus.OK,
    ]
    assert completion.served_by.key_id == k2.key_id


# Budgets, rotation and pool state


async def test_no_attempt_starts_without_enough_time(redis: Redis) -> None:
    s = Setup(redis)
    k1, k2 = s.keys(s.gemini, 2)
    provider = ScriptedProvider(s.gemini, by_key((k1, [Hang(5)]), (k2, [OK])))
    config = RouterConfig(attempt_timeout_s=0.6, turn_budget_s=1.0, min_attempt_s=0.5)
    router, _ = s.router([provider], [k1, k2], config)

    completion = await ask(router)

    assert completion.value is None
    assert provider.keys_called() == [k1.secret.get_secret_value()]  # 0.4 s left: not enough


async def test_keys_take_turns(redis: Redis) -> None:
    s = Setup(redis)
    k1, k2 = s.keys(s.gemini, 2)
    provider = ScriptedProvider(s.gemini, {k.secret.get_secret_value(): [OK] for k in (k1, k2)})
    router, _ = s.router([provider], [k1, k2], FAST)

    served = [(await ask(router)).served_by.key_id for _ in range(4)]

    assert served == [k1.key_id, k2.key_id, k1.key_id, k2.key_id]


async def test_no_usable_keys_returns_at_once(redis: Redis) -> None:
    s = Setup(redis)
    router, _ = s.router([ScriptedProvider(s.gemini, {})], [], FAST)
    completion = await ask(router)
    assert (completion.value, completion.calls) == (None, ())
    assert completion.latency_ms < 100


async def test_a_short_cooldown_never_shortens_a_longer_state(redis: Redis) -> None:
    s = Setup(redis)
    (key,) = s.keys(s.gemini, 1)
    pool = KeyPool(redis, [key])
    await pool.mark(key, KeyState.EXHAUSTED, 3600)
    await pool.mark(key, KeyState.COOLING, 10)
    key_state, left = await state(pool, key)
    assert key_state is KeyState.EXHAUSTED
    assert left is not None and left > 3500
    await pool.mark(key, KeyState.HEALTHY, 0)
    assert await pool.available(s.gemini) == [key]


def test_repeated_keys_are_pooled_once() -> None:
    keys = pool_keys("gemini", ["a-key", "b-key", "a-key"])
    assert len(keys) == 2
    assert keys[0].key_id.startswith("gemini-")
    assert "a-key" not in keys[0].key_id
    assert "a-key" not in repr(keys[0])


# Keys never leak


async def test_no_key_appears_in_logs_or_records(
    redis: Redis, capsys: pytest.CaptureFixture[str]
) -> None:
    """Real providers over a fake network that echoes the key back in every error body."""
    configure_logging(LogLevel.DEBUG)
    gemini_secret = f"AIzaSy-test-{uuid.uuid4().hex}"
    openrouter_secret = f"sk-or-v1-test-{uuid.uuid4().hex}"
    replies = iter(
        [
            httpx.Response(
                400,
                json={
                    "error": {
                        "message": f"API key not valid: {gemini_secret}",
                        "details": [{"reason": "API_KEY_INVALID"}],
                    }
                },
            ),
            httpx.Response(500, json={"error": {"message": f"boom {openrouter_secret}"}}),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return next(replies)

    price = Price(Decimal(0), Decimal(0))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers: list[Provider] = [
            GeminiProvider(client, "gemini-test", price),
            OpenRouterProvider(client, ["m:free"], price),
        ]
        keys = pool_keys("gemini", [gemini_secret]) + pool_keys("openrouter", [openrouter_secret])
        router = LlmRouter(providers, KeyPool(redis, keys), FAST)
        completion = await ask(router)
        await redis.delete(f"llm:key:{keys[0].key_id}")

    assert completion.value is None
    assert [c.status for c in completion.calls] == [CallStatus.AUTH_FAILED, CallStatus.SERVER_ERROR]
    captured = capsys.readouterr()
    for text in (captured.out, captured.err, repr(completion)):
        assert gemini_secret not in text
        assert openrouter_secret not in text
    assert "llm_key_disabled" in captured.out


# Storage


async def test_every_attempt_is_stored_without_keys(session: AsyncSession, redis: Redis) -> None:
    s = Setup(redis)
    k1, k2 = s.keys(s.gemini, 2)
    provider = ScriptedProvider(s.gemini, by_key((k1, [rate_limited()]), (k2, [OK])))
    router, _ = s.router([provider], [k1, k2], FAST)
    completion = await ask(router)

    await LlmCallRepository(session).add(completion.calls)
    rows = (
        await session.scalars(
            select(LlmCall)
            .where(LlmCall.request_id == completion.calls[0].request_id)
            .order_by(LlmCall.attempt)
        )
    ).all()

    assert [(r.attempt, r.status, r.key_id) for r in rows] == [
        (1, "rate_limited", k1.key_id),
        (2, "ok", k2.key_id),
    ]
    assert (rows[1].input_tokens, rows[1].output_tokens) == (50, 5)
    assert rows[1].cost_usd == Decimal("0.00002000")  # 50 x 0.25 + 5 x 1.50 per million
    assert rows[0].cost_usd is None
    assert all(r.key_id != k.secret.get_secret_value() for r in rows for k in (k1, k2))
