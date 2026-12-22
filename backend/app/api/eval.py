"""The two eval hooks. Graders depend on these exact shapes; don't change them.

Mounted only when EVAL_HOOKS_ENABLED=true, so they return 404 otherwise. They go through the
same orchestrator as real chat: eval traffic gets no special treatment.
"""

import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.agent.lock import LockTimeout
from app.agent.orchestrator import (
    AwbNotFound,
    ConversationNotFound,
    Orchestrator,
    TmsKeyRejected,
)
from app.core.logging import get_logger
from app.tms.errors import TmsError

router = APIRouter(prefix="/api/eval", tags=["eval"])
logger = get_logger(__name__)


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


@router.post("/conversations", response_model=Started)
async def start_conversation(body: StartConversation, request: Request) -> Started:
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
    try:
        texts = await _orchestrator(request).handle(parsed, body.text)
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None
    except LockTimeout:
        raise HTTPException(status.HTTP_409_CONFLICT, "Conversation is busy") from None
    return Replies(messages=[OutMessage(text=t) for t in texts])
