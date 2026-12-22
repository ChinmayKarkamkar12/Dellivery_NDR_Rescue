"""Types shared by the LLM providers, the key pool and the router."""

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from pydantic import SecretStr


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True)
class Message:
    role: Role
    text: str


class CallStatus(StrEnum):
    """How one attempt ended. Stored in `llm_calls.status`."""

    OK = "ok"
    INVALID_OUTPUT = "invalid_output"  # answered, but not JSON that fits the schema
    RATE_LIMITED = "rate_limited"
    QUOTA_EXHAUSTED = "quota_exhausted"  # daily quota or no credits
    AUTH_FAILED = "auth_failed"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    BAD_REQUEST = "bad_request"


class ProviderError(Exception):
    """A failed attempt. `detail` is safe to log: status codes and error codes, never a body."""

    def __init__(self, status: CallStatus, detail: str, retry_after_s: float | None = None) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail
        self.retry_after_s = retry_after_s


@dataclass(frozen=True)
class ProviderReply:
    text: str
    model: str  # the model that actually answered
    input_tokens: int | None
    output_tokens: int | None


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input_per_m: Decimal
    output_per_m: Decimal

    def cost(self, input_tokens: int | None, output_tokens: int | None) -> Decimal | None:
        if input_tokens is None or output_tokens is None:
            return None
        total = input_tokens * self.input_per_m + output_tokens * self.output_per_m
        return (total / 1_000_000).quantize(Decimal("0.00000001"))


@dataclass(frozen=True)
class PoolKey:
    provider: str
    key_id: str  # a label that is safe to store and log
    secret: SecretStr = field(repr=False)


@dataclass(frozen=True)
class CallRecord:
    """One attempt, as stored in `llm_calls`. Never holds a key or any message text."""

    request_id: uuid.UUID
    attempt: int
    conversation_id: uuid.UUID | None
    provider: str
    model: str
    key_id: str
    status: CallStatus
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: Decimal | None
    latency_ms: int
