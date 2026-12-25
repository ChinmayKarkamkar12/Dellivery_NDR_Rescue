"""The ops console's API. Sign in once; a signed, HttpOnly, SameSite=Strict cookie does the
rest, so another site can't act with it.

Mounted only when CONSOLE_PASSWORD is set.
"""

import asyncio
import hmac
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.orchestrator import ConversationNotFound
from app.api.limits import client_address
from app.console import brands as brands_console
from app.console import metrics, queries
from app.console.takeover import NotTakenOver, OptedOut, PromiseBlocked, TakeoverService
from app.core.security import ConsoleSessions, PiiCipher
from app.core.settings import Environment, Settings, split_list
from app.db.enums import ConversationState, Language, ReasonCode
from app.db.repositories import OutboxRepository
from app.llm.pool import KeyPool, KeyState, pool_keys
from app.voice.service import VoiceCalls

COOKIE = "console_session"
FAILED_LOGINS = 30  # wrong passwords per client address in five minutes
FAILED_LOGIN_COUNTER = "console-logins"
FAILED_LOGINS_TOTAL = 100  # across all addresses, which a caller can make up
STREAM_POLL_S = 2.0
STREAM_PING_S = 15.0
STREAM_MAX_S = 300.0


def _user(request: Request) -> str:
    sessions: ConsoleSessions = request.app.state.console_sessions
    user = sessions.user(request.cookies.get(COOKIE, ""), int(time.time()))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first")
    return user


User = Annotated[str, Depends(_user)]

public = APIRouter(prefix="/api/console", tags=["console"])
router = APIRouter(prefix="/api/console", tags=["console"], dependencies=[Depends(_user)])


def _db(request: Request) -> async_sessionmaker[AsyncSession]:
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    return sessions


class Login(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user: str = Field(max_length=100)
    password: str = Field(max_length=200)


class Me(BaseModel):
    user: str


@public.post("/login", response_model=Me)
async def login(body: Login, request: Request, response: Response) -> Me:
    settings: Settings = request.app.state.settings
    redis: Redis = request.app.state.redis
    window = int(time.time() // 300)
    key = f"{FAILED_LOGIN_COUNTER}:{client_address(request)}:{window}"
    total = f"{FAILED_LOGIN_COUNTER}:all:{window}"
    mine, everyone = await redis.mget(key, total)
    if int(mine or 0) >= FAILED_LOGINS or int(everyone or 0) >= FAILED_LOGINS_TOTAL:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many tries; wait a while")
    if settings.console_password is None:  # the router is only mounted with one
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    expected = settings.console_password.get_secret_value()
    # Both compared every time, so the timing says nothing about which was wrong.
    user_ok = hmac.compare_digest(body.user.encode(), settings.console_user.encode())
    password_ok = hmac.compare_digest(body.password.encode(), expected.encode())
    if not (user_ok and password_ok):
        for counter in (key, total):
            await redis.incr(counter)
            await redis.expire(counter, 300)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong user or password")
    sessions: ConsoleSessions = request.app.state.console_sessions
    lifetime = settings.console_session_s
    response.set_cookie(
        COOKIE,
        sessions.token(settings.console_user, int(time.time()) + lifetime),
        max_age=lifetime,
        httponly=True,
        samesite="strict",
        secure=settings.env in (Environment.STAGING, Environment.PRODUCTION),
        path="/api/console",
    )
    return Me(user=settings.console_user)


@public.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/api/console")


@router.get("/me", response_model=Me)
async def me(user: User) -> Me:
    return Me(user=user)


# The live list


def _filters(
    brand: str | None = None,
    reason_code: ReasonCode | None = None,
    state: ConversationState | None = None,
    language: Language | None = None,
    needs_human: bool | None = None,
    awb: Annotated[str | None, Query(max_length=60)] = None,
    since: date | None = None,
    until: date | None = None,
) -> queries.Filters:
    return queries.Filters(brand, reason_code, state, language, needs_human, awb, since, until)


Filtered = Annotated[queries.Filters, Depends(_filters)]
Limit = Annotated[int, Query(ge=1, le=200)]


class Row(BaseModel):
    id: uuid.UUID
    awb: str
    brand: str
    reason_code: ReasonCode
    attempt_no: int
    state: ConversationState
    language: Language | None
    needs_human: bool
    bot_paused: bool
    last_activity_at: datetime


class Conversations(BaseModel):
    rows: list[Row]
    total: int
    # Pass both back for the next page; null on the last one.
    next_before: datetime | None
    next_before_id: uuid.UUID | None


async def _page(
    request: Request,
    filters: queries.Filters,
    limit: int,
    before: tuple[datetime, uuid.UUID] | None = None,
) -> Conversations:
    async with _db(request)() as session:
        page = await queries.list_conversations(session, filters, limit, before)
    after = page.next_before
    return Conversations(
        rows=[Row(**asdict(row)) for row in page.rows],
        total=page.total,
        next_before=after[0] if after else None,
        next_before_id=after[1] if after else None,
    )


@router.get("/conversations", response_model=Conversations)
async def conversations(
    request: Request,
    filters: Filtered,
    limit: Limit = 50,
    before: datetime | None = None,
    before_id: uuid.UUID | None = None,
) -> Conversations:
    cursor = (before, before_id) if before and before_id else None
    return await _page(request, filters, limit, cursor)


@router.get("/conversations/stream")
async def stream(request: Request, filters: Filtered, limit: Limit = 50) -> StreamingResponse:
    """The first page again whenever it changes, as `update` events."""

    async def events() -> AsyncIterator[str]:
        last = ""
        started = pinged = time.monotonic()
        yield "retry: 2000\n\n"
        while time.monotonic() - started < STREAM_MAX_S:
            if await request.is_disconnected():
                return
            body = (await _page(request, filters, limit)).model_dump_json()
            if body != last:
                last = body
                yield f"event: update\ndata: {body}\n\n"
                pinged = time.monotonic()
            elif time.monotonic() - pinged > STREAM_PING_S:
                yield ": ping\n\n"
                pinged = time.monotonic()
            await asyncio.sleep(STREAM_POLL_S)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


class Brands(BaseModel):
    brands: list[str]


@router.get("/brands", response_model=Brands)
async def brands(request: Request) -> Brands:
    async with _db(request)() as session:
        return Brands(brands=await queries.brand_names(session))


@router.get("/brand-settings")
async def brand_settings(request: Request) -> dict[str, Any]:
    async with _db(request)() as session:
        return {"brands": await brands_console.all_brands(session)}


@router.put("/brand-settings/{brand_id}")
async def change_brand(
    brand_id: int, body: brands_console.BrandSettings, request: Request, user: User
) -> dict[str, Any]:
    """Takes effect on the next message: nothing is cached."""
    async with _db(request).begin() as session:
        if not await brands_console.change(session, brand_id, body, user):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown brand")
    return await brand_settings(request)


@router.get("/brand-settings/{brand_id}/changes")
async def brand_changes(brand_id: int, request: Request) -> dict[str, Any]:
    async with _db(request)() as session:
        return {"changes": await brands_console.history(session, brand_id)}


# One conversation


async def _detail(request: Request, conversation_id: uuid.UUID) -> dict[str, Any]:
    cipher: PiiCipher = request.app.state.cipher
    async with _db(request)() as session:
        detail = await queries.conversation_detail(session, cipher, conversation_id)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation")
    return {**asdict(detail), "can_call": request.app.state.voice is not None}


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """Messages and shipment details are masked."""
    return await _detail(request, conversation_id)


@router.post("/conversations/{conversation_id}/reveal")
async def reveal(conversation_id: uuid.UUID, request: Request, user: User) -> dict[str, Any]:
    """The real details. Who asked goes on the timeline, committed before anything is sent."""
    cipher: PiiCipher = request.app.state.cipher
    async with _db(request).begin() as session:
        revealed = await queries.reveal(session, cipher, conversation_id, user)
    if revealed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation")
    return asdict(revealed)


def _takeovers(request: Request) -> TakeoverService:
    service: TakeoverService = request.app.state.takeovers
    return service


@router.post("/conversations/{conversation_id}/takeover")
async def take_over(conversation_id: uuid.UUID, request: Request, user: User) -> dict[str, Any]:
    try:
        await _takeovers(request).take_over(conversation_id, user)
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None
    return await _detail(request, conversation_id)


@router.post("/conversations/{conversation_id}/handback")
async def hand_back(conversation_id: uuid.UUID, request: Request, user: User) -> dict[str, Any]:
    try:
        await _takeovers(request).hand_back(conversation_id, user)
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None
    return await _detail(request, conversation_id)


@router.post("/conversations/{conversation_id}/call")
async def call_customer(conversation_id: uuid.UUID, request: Request, user: User) -> dict[str, str]:
    """Ring the demo phone about this conversation. One call each, with a daily limit."""
    calls: VoiceCalls | None = request.app.state.voice
    if calls is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Calling is not set up")
    try:
        return {"result": await calls.call(conversation_id, by=user)}
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None


class Reply(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=2000)


@router.post("/conversations/{conversation_id}/reply")
async def reply(conversation_id: uuid.UUID, body: Reply, request: Request) -> dict[str, Any]:
    try:
        await _takeovers(request).reply(conversation_id, body.text)
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None
    except NotTakenOver:
        raise HTTPException(status.HTTP_409_CONFLICT, "Take over the conversation first") from None
    except OptedOut:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The customer opted out; no more messages"
        ) from None
    except PromiseBlocked as blocked:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Not sent: it promises something we can't ({', '.join(blocked.promises)})",
        ) from None
    return await _detail(request, conversation_id)


# Metrics and alerts


async def _key_health(request: Request) -> list[dict[str, Any]]:
    settings: Settings = request.app.state.settings
    keys = [
        *pool_keys("gemini", split_list(settings.gemini_api_keys)),
        *pool_keys("openrouter", split_list(settings.openrouter_api_keys)),
    ]
    return [asdict(health) for health in await KeyPool(request.app.state.redis, keys).health()]


@router.get("/metrics")
async def read_metrics(request: Request, filters: Filtered) -> dict[str, Any]:
    async with _db(request)() as session:
        found = await metrics.records(session, filters)
        since = queries.ist_start(filters.since) if filters.since else None
        llm = await metrics.llm_use(session, since)
    settings: Settings = request.app.state.settings
    cost = metrics.cost_of(found, float(settings.usd_inr), float(settings.message_cost_inr))
    return {
        **asdict(metrics.calculate(found)),
        "cost": asdict(cost),
        "llm": {**asdict(llm), "keys": await _key_health(request)},
    }


@router.get("/alerts")
async def alerts(request: Request) -> dict[str, Any]:
    cipher: PiiCipher = request.app.state.cipher
    async with _db(request)() as session:
        dead = await OutboxRepository(session, cipher).dead_letters()
        waiting = await queries.list_conversations(
            session, queries.Filters(needs_human=True), limit=1
        )
    return {
        "dead_letters": [asdict(letter) for letter in dead],
        "keys": [k for k in await _key_health(request) if k["state"] is not KeyState.HEALTHY],
        "needs_human": waiting.total,
    }
