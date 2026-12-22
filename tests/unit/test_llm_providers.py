import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.llm.providers import GeminiProvider, OpenRouterProvider, next_midnight
from app.llm.router import json_schema_for
from app.llm.types import CallStatus, Message, Price, ProviderError, Role
from app.tms.commands import Slot

FREE = Price(Decimal(0), Decimal(0))
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
MESSAGES = [Message(Role.USER, "hi"), Message(Role.ASSISTANT, "{}"), Message(Role.USER, "fix")]

Handler = Callable[[httpx.Request], httpx.Response]


def client(handler: Handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def gemini(handler: Handler, thinking: str | None = "minimal") -> GeminiProvider:
    return GeminiProvider(client(handler), "gemini-test", FREE, thinking_level=thinking)


def openrouter(
    handler: Handler, models: tuple[str, ...] = ("a:free", "b:free")
) -> OpenRouterProvider:
    return OpenRouterProvider(client(handler), list(models), FREE)


def respond(status: int, body: Any, headers: dict[str, str] | None = None) -> Handler:
    return lambda request: httpx.Response(status, json=body, headers=headers)


async def gemini_error(
    status: int, body: Any, headers: dict[str, str] | None = None
) -> ProviderError:
    with pytest.raises(ProviderError) as caught:
        await gemini(respond(status, body, headers)).complete("k", "sys", MESSAGES, SCHEMA, 1)
    return caught.value


async def openrouter_error(
    status: int, body: Any, headers: dict[str, str] | None = None
) -> ProviderError:
    with pytest.raises(ProviderError) as caught:
        await openrouter(respond(status, body, headers)).complete("k", "sys", MESSAGES, SCHEMA, 1)
    return caught.value


# Gemini


async def test_gemini_request_and_reply() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"ok":'}, {"text": " true}"}]}}],
                "usageMetadata": {
                    "promptTokenCount": 40,
                    "candidatesTokenCount": 6,
                    "thoughtsTokenCount": 4,
                },
                "modelVersion": "gemini-test-001",
            },
        )

    reply = await gemini(handler).complete("secret-key", "be brief", MESSAGES, SCHEMA, 2)

    assert (reply.text, reply.model) == ('{"ok": true}', "gemini-test-001")
    assert (reply.input_tokens, reply.output_tokens) == (40, 10)  # thinking counts as output
    request = seen[0]
    assert request.url.path.endswith("/models/gemini-test:generateContent")
    assert "secret-key" not in str(request.url)  # in a header, never the URL
    assert request.headers["x-goog-api-key"] == "secret-key"
    body = json.loads(request.content)
    assert body["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    config = body["generationConfig"]
    assert config["temperature"] == 0
    assert config["responseJsonSchema"] == SCHEMA
    assert config["thinkingConfig"] == {"thinkingLevel": "minimal"}


async def test_gemini_without_thinking_setting_sends_none() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"candidates": []})

    reply = await gemini(handler, thinking=None).complete("k", "s", MESSAGES, SCHEMA, 1)
    assert reply.text == ""  # a blocked or empty answer: the router treats it as invalid
    assert "thinkingConfig" not in seen[0]["generationConfig"]


async def test_gemini_invalid_key_is_an_auth_failure_despite_the_400() -> None:
    error = await gemini_error(
        400,
        {
            "error": {
                "code": 400,
                "message": "API key not valid.",
                "status": "INVALID_ARGUMENT",
                "details": [{"@type": "x.ErrorInfo", "reason": "API_KEY_INVALID"}],
            }
        },
    )
    assert error.status is CallStatus.AUTH_FAILED
    assert "API_KEY_INVALID" in error.detail


async def test_gemini_per_minute_limit_cools_for_the_retry_delay() -> None:
    error = await gemini_error(
        429,
        {
            "error": {
                "status": "RESOURCE_EXHAUSTED",
                "details": [
                    {"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}]},
                    {"retryDelay": "17s"},
                ],
            }
        },
    )
    assert (error.status, error.retry_after_s) == (CallStatus.RATE_LIMITED, 17.0)


async def test_gemini_daily_quota_is_exhaustion() -> None:
    error = await gemini_error(
        429,
        {
            "error": {
                "status": "RESOURCE_EXHAUSTED",
                "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProject-Free"}]}],
            }
        },
    )
    assert error.status is CallStatus.QUOTA_EXHAUSTED


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, CallStatus.AUTH_FAILED),
        (403, CallStatus.AUTH_FAILED),
        (429, CallStatus.RATE_LIMITED),
        (500, CallStatus.SERVER_ERROR),
        (503, CallStatus.SERVER_ERROR),
        (400, CallStatus.BAD_REQUEST),
        (404, CallStatus.BAD_REQUEST),
    ],
)
async def test_gemini_status_codes(status: int, expected: CallStatus) -> None:
    assert (await gemini_error(status, {"error": {"code": status}})).status is expected


async def test_gemini_non_json_error_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>bad gateway</html>")

    with pytest.raises(ProviderError) as caught:
        await gemini(handler).complete("k", "s", MESSAGES, SCHEMA, 1)
    assert caught.value.status is CallStatus.SERVER_ERROR


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (httpx.ReadTimeout("slow"), CallStatus.TIMEOUT),
        (httpx.ConnectTimeout("slow"), CallStatus.TIMEOUT),
        (httpx.ConnectError("refused"), CallStatus.SERVER_ERROR),
    ],
)
async def test_network_failures(exception: Exception, expected: CallStatus) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exception

    with pytest.raises(ProviderError) as caught:
        await gemini(handler).complete("k", "s", MESSAGES, SCHEMA, 1)
    assert caught.value.status is expected


# OpenRouter


async def test_openrouter_request_and_reply() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "model": "b:free",
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 9},
            },
        )

    reply = await openrouter(handler).complete("or-key", "be brief", MESSAGES, SCHEMA, 2)

    assert (reply.text, reply.model, reply.input_tokens, reply.output_tokens) == (
        '{"ok": true}',
        "b:free",
        120,
        9,
    )
    request = seen[0]
    assert request.headers["authorization"] == "Bearer or-key"
    body = json.loads(request.content)
    assert body["models"] == ["a:free", "b:free"]
    assert "model" not in body
    assert body["reasoning"] == {"enabled": False}
    assert body["response_format"] == {"type": "json_object"}
    system = body["messages"][0]
    assert system["role"] == "system"
    assert system["content"].startswith("be brief")
    assert json.dumps(SCHEMA, separators=(",", ":")) in system["content"]
    assert [m["role"] for m in body["messages"][1:]] == ["user", "assistant", "user"]


async def test_openrouter_single_model_uses_the_model_field() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": None}}]})

    reply = await openrouter(handler, models=("only:free",)).complete("k", "s", [], SCHEMA, 1)
    assert reply.text == ""
    assert seen[0]["model"] == "only:free"
    assert "models" not in seen[0]


def test_openrouter_needs_a_model() -> None:
    with pytest.raises(ValueError, match="at least one model"):
        OpenRouterProvider(client(respond(200, {})), [], FREE)


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"error": {"message": "User not found.", "code": 401}}, CallStatus.AUTH_FAILED),
        (402, {"error": {"message": "Insufficient credits"}}, CallStatus.QUOTA_EXHAUSTED),
        (
            429,
            {"error": {"message": "Rate limit exceeded: free-models-per-day"}},
            CallStatus.QUOTA_EXHAUSTED,
        ),
        (403, {"error": {"message": "Input was flagged by moderation"}}, CallStatus.BAD_REQUEST),
        (408, {"error": {"message": "timed out"}}, CallStatus.SERVER_ERROR),
        (502, {"error": {"message": "provider down"}}, CallStatus.SERVER_ERROR),
        (200, {"error": {"message": "provider down", "code": 502}}, CallStatus.SERVER_ERROR),
    ],
)
async def test_openrouter_errors(status: int, body: Any, expected: CallStatus) -> None:
    assert (await openrouter_error(status, body)).status is expected


async def test_openrouter_upstream_rate_limit_waits_for_retry_after() -> None:
    error = await openrouter_error(
        429,
        {"error": {"metadata": {"raw": "a:free is temporarily rate-limited upstream"}}},
        headers={"Retry-After": "7"},
    )
    assert (error.status, error.retry_after_s) == (CallStatus.RATE_LIMITED, 7.0)
    assert "upstream" in error.detail


async def test_error_detail_never_includes_the_body() -> None:
    error = await openrouter_error(500, {"error": {"message": "echo: sk-or-secret-123"}})
    assert "secret" not in error.detail
    assert "secret" not in str(error)


# Helpers


def test_daily_resets() -> None:
    late_pacific = datetime(2026, 12, 23, 7, 30, tzinfo=UTC)  # 23:30 on the 22nd in California
    gemini_reset = gemini(respond(200, {})).quota_resets_at(late_pacific)
    assert gemini_reset == datetime(2026, 12, 23, 8, 0, tzinfo=UTC)
    assert next_midnight(late_pacific) == datetime(2026, 12, 24, 0, 0, tzinfo=UTC)


def test_price() -> None:
    price = Price(Decimal("0.25"), Decimal("1.50"))
    assert price.cost(1_000, 100) == Decimal("0.00040000")
    assert price.cost(None, 100) is None


class _Nested(BaseModel):
    slot: Slot | None
    count: int = 0


def test_schema_is_inlined_without_titles_or_defaults() -> None:
    schema = json_schema_for(_Nested)
    text = json.dumps(schema)
    assert "$ref" not in text
    assert "$defs" not in text
    assert "title" not in text
    assert "default" not in text
    assert {"enum": ["morning", "afternoon", "evening"], "type": "string"} in (
        schema["properties"]["slot"]["anyOf"]
    )
