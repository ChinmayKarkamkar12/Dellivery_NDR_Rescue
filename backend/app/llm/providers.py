"""LLM providers over plain HTTP: Gemini (native JSON schema) and OpenRouter (JSON mode).

Each provider turns every failure into a ProviderError with a CallStatus, so the router can
decide what to do with the key. Error details never include a response body: providers echo
parts of the request in error messages, and that could include the key.
"""

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, time, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import httpx

from app.llm.types import CallStatus, Message, Price, ProviderError, ProviderReply, Role

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
PACIFIC = ZoneInfo("America/Los_Angeles")  # Gemini daily quotas reset at midnight Pacific

# Used when a 429 doesn't say how long to wait.
DEFAULT_COOLDOWN_S = 30.0


class Provider(Protocol):
    name: str
    model: str
    price: Price

    async def complete(
        self,
        key: str,
        system: str,
        messages: Sequence[Message],
        json_schema: Mapping[str, Any],
        timeout_s: float,
    ) -> ProviderReply: ...

    def quota_resets_at(self, now: datetime) -> datetime:
        """When a daily quota that ran out at `now` comes back."""
        ...


def next_midnight(now: datetime, zone: ZoneInfo | None = None) -> datetime:
    local = now.astimezone(zone or UTC)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(0), tzinfo=local.tzinfo)
    return midnight.astimezone(UTC)


def _retry_after_header(headers: httpx.Headers) -> float | None:
    value = headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _error_of(payload: Mapping[str, Any]) -> dict[str, Any]:
    error = payload.get("error")
    return error if isinstance(error, dict) else {}


async def _post(
    client: httpx.AsyncClient,
    url: str,
    headers: Mapping[str, str],
    body: Mapping[str, Any],
    timeout_s: float,
) -> httpx.Response:
    try:
        return await client.post(url, headers=dict(headers), json=body, timeout=timeout_s)
    except httpx.TimeoutException as exc:
        raise ProviderError(CallStatus.TIMEOUT, type(exc).__name__) from None
    except httpx.TransportError as exc:
        # The exception text can contain the URL, so only its type is kept.
        raise ProviderError(CallStatus.SERVER_ERROR, type(exc).__name__) from None


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        client: httpx.AsyncClient,
        model: str,
        price: Price,
        thinking_level: str | None = None,
        base_url: str = GEMINI_URL,
    ) -> None:
        self._client = client
        self.model = model
        self.price = price
        self._thinking_level = thinking_level
        self._base_url = base_url

    async def complete(
        self,
        key: str,
        system: str,
        messages: Sequence[Message],
        json_schema: Mapping[str, Any],
        timeout_s: float,
    ) -> ProviderReply:
        config: dict[str, Any] = {
            "temperature": 0,
            "responseMimeType": "application/json",
            "responseJsonSchema": json_schema,
        }
        if self._thinking_level:
            config["thinkingConfig"] = {"thinkingLevel": self._thinking_level}
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [
                {
                    "role": "model" if message.role is Role.ASSISTANT else "user",
                    "parts": [{"text": message.text}],
                }
                for message in messages
            ],
            "generationConfig": config,
        }
        # The key goes in a header: a query parameter would put it in URLs that get logged.
        response = await _post(
            self._client,
            f"{self._base_url}/models/{self.model}:generateContent",
            {"x-goog-api-key": key},
            body,
            timeout_s,
        )
        payload = _json_body(response)
        if response.status_code != 200:
            raise gemini_error(response.status_code, payload, response.headers)

        candidates = payload.get("candidates") or [{}]
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
        usage = payload.get("usageMetadata") or {}
        output = usage.get("candidatesTokenCount")
        if output is not None:
            output += usage.get("thoughtsTokenCount", 0)  # thinking is billed as output
        return ProviderReply(
            text=text,
            model=payload.get("modelVersion") or self.model,
            input_tokens=usage.get("promptTokenCount"),
            output_tokens=output,
        )

    def quota_resets_at(self, now: datetime) -> datetime:
        return next_midnight(now, PACIFIC)


_AUTH_REASONS = {"API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED", "API_KEY_HTTP_REFERRER_BLOCKED"}


def _gemini_retry_delay(details: Sequence[Any]) -> float | None:
    for detail in details:
        if isinstance(detail, dict) and "retryDelay" in detail:
            match = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(detail["retryDelay"]))
            if match:
                return float(match.group(1))
    return None


def gemini_error(status: int, payload: Mapping[str, Any], headers: httpx.Headers) -> ProviderError:
    error = _error_of(payload)
    details = [d for d in error.get("details", []) if isinstance(d, dict)]
    reasons = {str(d.get("reason")) for d in details if d.get("reason")}
    code = f"http {status} {error.get('status', '')}".strip()
    if reasons:
        code += f" {','.join(sorted(reasons))}"

    # An invalid key comes back as 400 INVALID_ARGUMENT, not 401.
    if status in (401, 403) or reasons & _AUTH_REASONS:
        return ProviderError(CallStatus.AUTH_FAILED, code)
    if status == 429:
        quota_ids = [
            str(violation.get("quotaId", ""))
            for detail in details
            for violation in detail.get("violations", [])
            if isinstance(violation, dict)
        ]
        if any("PerDay" in quota_id for quota_id in quota_ids):
            return ProviderError(CallStatus.QUOTA_EXHAUSTED, code + " per-day")
        delay = _gemini_retry_delay(details) or _retry_after_header(headers)
        return ProviderError(CallStatus.RATE_LIMITED, code, delay or DEFAULT_COOLDOWN_S)
    if status == 408 or status >= 500:
        return ProviderError(CallStatus.SERVER_ERROR, code)
    return ProviderError(CallStatus.BAD_REQUEST, code)


class OpenRouterProvider:
    name = "openrouter"

    def __init__(
        self,
        client: httpx.AsyncClient,
        models: Sequence[str],
        price: Price,
        base_url: str = OPENROUTER_URL,
    ) -> None:
        if not models:
            raise ValueError("OpenRouter needs at least one model")
        self._client = client
        self._models = list(models)
        self.model = self._models[0]
        self.price = price
        self._base_url = base_url

    async def complete(
        self,
        key: str,
        system: str,
        messages: Sequence[Message],
        json_schema: Mapping[str, Any],
        timeout_s: float,
    ) -> ProviderReply:
        # JSON mode doesn't enforce the schema, so it goes in the prompt and the router
        # validates the answer.
        prompt = f"{system}\n\nReply with one JSON object matching this JSON schema:\n"
        prompt += json.dumps(json_schema, separators=(",", ":"))
        body: dict[str, Any] = {
            "messages": [
                {"role": "system", "content": prompt},
                *({"role": m.role.value, "content": m.text} for m in messages),
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
            # The free models are reasoning models; reasoning takes them from ~1 s to ~8 s.
            "reasoning": {"enabled": False},
        }
        if len(self._models) == 1:
            body["model"] = self.model
        else:
            body["models"] = self._models  # OpenRouter tries them in order
        response = await _post(
            self._client,
            f"{self._base_url}/chat/completions",
            {"Authorization": f"Bearer {key}"},
            body,
            timeout_s,
        )
        payload = _json_body(response)
        if response.status_code != 200 or "error" in payload:
            raise openrouter_error(response.status_code, payload, response.headers)

        choices = payload.get("choices") or [{}]
        text = (choices[0].get("message") or {}).get("content") or ""
        usage = payload.get("usage") or {}
        return ProviderReply(
            text=text,
            model=payload.get("model") or self.model,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )

    def quota_resets_at(self, now: datetime) -> datetime:
        return next_midnight(now)  # free-model daily limits reset at midnight UTC


def openrouter_error(
    status: int, payload: Mapping[str, Any], headers: httpx.Headers
) -> ProviderError:
    error = _error_of(payload)
    if status == 200:  # an error reported inside a 200
        status = int(error.get("code") or 502)
    code = f"http {status}"
    text = json.dumps(error).lower()

    if status == 401:
        return ProviderError(CallStatus.AUTH_FAILED, code)
    if status == 402:
        return ProviderError(CallStatus.QUOTA_EXHAUSTED, code + " no credits")
    if status == 429:
        if "per-day" in text or "per day" in text:
            return ProviderError(CallStatus.QUOTA_EXHAUSTED, code + " per-day")
        wait = _retry_after_header(headers)
        reset = headers.get("x-ratelimit-reset")
        if wait is None and reset and reset.isdigit():
            wait = max(0.0, int(reset) / 1000 - datetime.now(UTC).timestamp())
        upstream = " upstream" if "upstream" in text else ""
        return ProviderError(CallStatus.RATE_LIMITED, code + upstream, wait or DEFAULT_COOLDOWN_S)
    if status == 408 or status >= 500:
        return ProviderError(CallStatus.SERVER_ERROR, code)
    # 403 here means the input was flagged by moderation: the key is fine.
    return ProviderError(CallStatus.BAD_REQUEST, code)
