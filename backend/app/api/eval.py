"""The two eval hooks. Graders depend on these exact shapes; don't change them.

Mounted only when EVAL_HOOKS_ENABLED=true, so they return 404 otherwise. They go through the
same orchestrator as real chat: eval traffic gets no special treatment.
"""

import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from redis.asyncio import Redis

from app.agent.lock import LockTimeout
from app.agent.orchestrator import (
    AwbNotFound,
    ConversationNotFound,
    Orchestrator,
    TmsKeyRejected,
)
from app.api.limits import client_address, count
from app.core.logging import get_logger
from app.tms.errors import TmsError

router = APIRouter(prefix="/api/eval", tags=["eval"])
logger = get_logger(__name__)

# Far above what a grader or the load test needs; they only stop a flood.
STARTS_PER_MINUTE = 120  # per client address
STARTS_PER_MINUTE_TOTAL = 300  # across everyone, whatever address they claim
TURNS_PER_MINUTE = 60  # per conversation: each turn can cost a model call


class _Body(BaseModel):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)


class StartConversation(_Body):
    awb: str = Field(min_length=1, max_length=64)
    tms_api_key: SecretStr = Field(min_length=1, max_length=512)


class CustomerMessage(_Body):
    text: str = Field(min_length=1, max_length=4000)


class OutMessage(BaseModel):
    text: str


class Started(BaseModel):
    conversation_id: str
    messages: list[OutMessage]


class Replies(BaseModel):
    messages: list[OutMessage]


def _orchestrator(request: Request) -> Orchestrator:
    orchestrator: Orchestrator = request.app.state.orchestrator
    return orchestrator


def _too_many() -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests; wait a minute")


@router.post("/conversations", response_model=Started)
async def start_conversation(body: StartConversation, request: Request) -> Started:
    redis: Redis = request.app.state.redis
    # The visitor's own limit first, so one who is over it doesn't use up everyone's.
    if (
        await count(redis, f"eval-starts:{client_address(request)}", 60) > STARTS_PER_MINUTE
        or await count(redis, "eval-starts:all", 60) > STARTS_PER_MINUTE_TOTAL
    ):
        raise _too_many()
    try:
        conversation_id, texts = await _orchestrator(request).start_for_awb(
            body.awb.strip(), body.tms_api_key.get_secret_value().strip()
        )
    except AwbNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No NDR found for this AWB") from None
    except TmsKeyRejected:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The TMS rejected this key") from None
    except TmsError as error:
        logger.error("eval_start_failed", error=type(error).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "TMS unavailable") from None
    return Started(
        conversation_id=str(conversation_id), messages=[OutMessage(text=t) for t in texts]
    )


@router.post("/conversations/{conversation_id}/messages", response_model=Replies)
async def send_message(conversation_id: str, body: CustomerMessage, request: Request) -> Replies:
    try:
        parsed = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None
    redis: Redis = request.app.state.redis
    if await count(redis, f"eval-turns:{parsed}", 60) > TURNS_PER_MINUTE:
        raise _too_many()
    try:
        texts = await _orchestrator(request).handle(parsed, body.text)
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None
    except LockTimeout:
        raise HTTPException(status.HTTP_409_CONFLICT, "Conversation is busy") from None
    return Replies(messages=[OutMessage(text=t) for t in texts])
