"""The customer chat page's API. A chat is opened only by its signed link token.

- GET  /api/chat/{token}            the conversation (messages after `after`), chips, card
- POST /api/chat/{token}/messages   the customer's message; answers once the turn is done
- GET  /api/chat/{token}/stream     the same view as Server-Sent Events, for live updates
- POST /api/chat/demo               a demo chat on a fresh TMS sandbox NDR (when enabled)
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis

from app.agent.chat import ChatService, ChatView, DemoUnavailable
from app.agent.lock import ConversationLock, LockTimeout
from app.agent.orchestrator import ConversationNotFound
from app.api.limits import client_address, count
from app.core.logging import get_logger
from app.core.security import ChatLinks
from app.db.enums import ConversationState, Language, ReasonCode, Sender
from app.tms.errors import TmsError

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = get_logger(__name__)

STREAM_POLL_S = 1.0
STREAM_PING_S = 15.0
STREAM_MAX_S = 300.0  # the browser reconnects; a stream never outlives a deploy for long
DEMO_LIMIT = 30  # demo chats per client address per hour; judges may share an office address
DEMO_COUNTER = "demo-chats"
DEMO_TOTAL_LIMIT = 200  # per hour across everyone, whatever address they claim
MESSAGES_PER_MINUTE = 20  # per chat: each message can cost a model call
MESSAGE_COUNTER = "chat-messages"


class ChatMessage(BaseModel):
    id: int
    sender: Sender
    text: str
    at: datetime


class Chip(BaseModel):
    label: str
    text: str


class Card(BaseModel):
    action: str
    day: str | None
    slot: str | None
    line1: str | None
    landmark: str | None
    pincode: str | None


class Chat(BaseModel):
    awb: str
    brand: str
    language: Language
    state: ConversationState
    ended: bool
    typing: bool
    messages: list[ChatMessage]
    quick_replies: list[Chip]
    confirm: Card | None


class CustomerText(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str = Field(min_length=1, max_length=2000)


class DemoRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    reason_code: ReasonCode
    language: Language


class DemoChat(BaseModel):
    token: str
    awb: str


def _service(request: Request) -> ChatService:
    service: ChatService = request.app.state.chat
    return service


def _conversation(request: Request, token: str) -> uuid.UUID:
    links: ChatLinks = request.app.state.links
    conversation_id = links.conversation(token)
    if conversation_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown chat")
    return conversation_id


async def _chat(request: Request, view: ChatView) -> Chat:
    typing = await ConversationLock(request.app.state.redis).is_held(view.conversation_id)
    return Chat(
        awb=view.awb,
        brand=view.brand,
        language=view.language,
        state=view.state,
        ended=view.ended,
        typing=typing,
        messages=[ChatMessage(id=m.id, sender=m.sender, text=m.text, at=m.at)
                  for m in view.messages],
        quick_replies=[Chip(label=c.label, text=c.text) for c in view.quick_replies],
        confirm=Card(**vars(view.confirm)) if view.confirm else None,
    )  # fmt: skip


async def _view(
    request: Request, conversation_id: uuid.UUID, after: int, lang: Language | None
) -> Chat:
    try:
        view = await _service(request).view(conversation_id, after, lang)
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown chat") from None
    return await _chat(request, view)


After = Annotated[int, Query(ge=0)]


@router.post("/demo", response_model=DemoChat)
async def start_demo(body: DemoRequest, request: Request) -> DemoChat:
    if not request.app.state.settings.demo_chat_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demo chats are off")
    redis: Redis = request.app.state.redis
    visitor = f"{DEMO_COUNTER}:{client_address(request)}"
    # The visitor's own limit first, so one who is over it doesn't use up everyone's.
    if (
        await count(redis, visitor, 3600) > DEMO_LIMIT
        or await count(redis, f"{DEMO_COUNTER}:all", 3600) > DEMO_TOTAL_LIMIT
    ):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many demo chats; try later")
    try:
        conversation_id = await _service(request).start_demo(body.reason_code, body.language)
    except DemoUnavailable:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demo chats are off") from None
    except TmsError as error:
        logger.error("demo_start_failed", error=type(error).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "TMS unavailable") from None
    links: ChatLinks = request.app.state.links
    view = await _service(request).view(conversation_id)
    return DemoChat(token=links.token(conversation_id), awb=view.awb)


@router.get("/{token}", response_model=Chat)
async def read_chat(
    token: str, request: Request, after: After = 0, lang: Language | None = None
) -> Chat:
    return await _view(request, _conversation(request, token), after, lang)


@router.post("/{token}/messages", response_model=Chat)
async def send_message(
    token: str, body: CustomerText, request: Request, after: After = 0,
    lang: Language | None = None,
) -> Chat:  # fmt: skip
    """Returns once the reply (and any write-back) is done, with messages after `after`."""
    conversation_id = _conversation(request, token)
    redis: Redis = request.app.state.redis
    if await count(redis, f"{MESSAGE_COUNTER}:{conversation_id}", 60) > MESSAGES_PER_MINUTE:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many messages; wait a minute")
    try:
        await _service(request).send(conversation_id, body.text.strip() or body.text)
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown chat") from None
    except LockTimeout:
        raise HTTPException(status.HTTP_409_CONFLICT, "Still answering; try again") from None
    return await _view(request, conversation_id, after, lang)


@router.get("/{token}/stream")
async def stream_chat(
    token: str, request: Request, after: After = 0, lang: Language | None = None
) -> StreamingResponse:
    """`update` events carry the same body as GET, with only new messages. The event id is
    the last message id, so a reconnecting EventSource picks up where it left off."""
    conversation_id = _conversation(request, token)
    resume = request.headers.get("Last-Event-ID", "")
    start = int(resume) if resume.isdigit() else after
    await _view(request, conversation_id, start, lang)  # 404 before the stream starts

    async def events() -> AsyncIterator[str]:
        last_id, last_shape = start, ""
        started = pinged = time.monotonic()
        yield "retry: 2000\n\n"
        while time.monotonic() - started < STREAM_MAX_S:
            if await request.is_disconnected():
                return
            chat = await _view(request, conversation_id, last_id, lang)
            shape = chat.model_dump_json(exclude={"messages"})
            if chat.messages or shape != last_shape:
                if chat.messages:
                    last_id = chat.messages[-1].id
                last_shape = shape
                yield f"id: {last_id}\nevent: update\ndata: {chat.model_dump_json()}\n\n"
                pinged = time.monotonic()
            elif time.monotonic() - pinged > STREAM_PING_S:
                yield ": ping\n\n"
                pinged = time.monotonic()
            await asyncio.sleep(STREAM_POLL_S)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
