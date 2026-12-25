"""Builds the conversation engine and its parts, for the web process and the worker alike."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.chat import ChatService
from app.agent.extraction import Extractor
from app.agent.orchestrator import Orchestrator, OrchestratorConfig
from app.core.security import PiiCipher
from app.core.settings import Settings, split_list
from app.llm.factory import build_router
from app.tms.client import create_http_client
from app.tms.registry import TmsClients
from app.voice.service import VoiceCalls
from app.workers.outbox import OutboxProcessor
from app.workers.reminders import ReminderSweeper


@dataclass(frozen=True)
class Runtime:
    orchestrator: Orchestrator
    outbox: OutboxProcessor
    clients: TmsClients
    reminders: ReminderSweeper
    chat: ChatService
    voice: VoiceCalls | None


@asynccontextmanager
async def build_runtime(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: PiiCipher,
    *,
    tms_transport: httpx.AsyncBaseTransport | None = None,
    voice_transport: httpx.AsyncBaseTransport | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AsyncIterator[Runtime]:
    """`tms_transport`, `voice_transport` and `now` are for tests: fakes and a fixed clock."""
    async with (
        create_http_client(settings.tms_base_url, tms_transport) as tms_http,
        httpx.AsyncClient(follow_redirects=False) as llm_http,
        httpx.AsyncClient(follow_redirects=False, transport=voice_transport) as voice_http,
    ):
        clients = TmsClients(tms_http, redis, cipher, sessions, now=now)
        outbox = OutboxProcessor(sessions, cipher, clients)
        has_llm = bool(
            split_list(settings.gemini_api_keys) or split_list(settings.openrouter_api_keys)
        )
        # Without any LLM key, every message is read by the rules alone.
        router = build_router(settings, redis, llm_http) if has_llm else None
        config = OrchestratorConfig(reminder_delay_s=settings.reminder_delay_s)
        orchestrator = Orchestrator(
            sessions, redis, cipher, Extractor(router), clients, outbox, config, now=now
        )
        demo_key = (
            settings.tms_api_key.get_secret_value()
            if settings.demo_chat_enabled and settings.tms_api_key is not None
            else None
        )
        chat = ChatService(sessions, cipher, orchestrator, clients, demo_key, now=now)
        voice = _voice(settings, sessions, chat, orchestrator, voice_http, now)
        reminders = ReminderSweeper(
            sessions,
            orchestrator,
            interval_s=settings.reminder_sweep_s,
            now=now,
            on_no_response=voice.call if voice else None,
        )
        yield Runtime(orchestrator, outbox, clients, reminders, chat, voice)


def _voice(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    chat: ChatService,
    orchestrator: Orchestrator,
    http: httpx.AsyncClient,
    now: Callable[[], datetime],
) -> VoiceCalls | None:
    """None unless every part of the calling setup is there."""
    sid, token = settings.twilio_account_sid, settings.twilio_auth_token
    sender, to = settings.twilio_from_number, settings.voice_call_to
    base = settings.public_base_url
    if not (sid and token and sender and to and base):
        return None

    def number(value: str) -> str:
        return "".join(value.split()).replace("-", "")  # a pasted number may have spaces

    return VoiceCalls(
        sessions,
        chat,
        orchestrator,
        http,
        account_sid=sid.strip(),
        auth_token=token.get_secret_value().strip(),
        from_number=number(sender),
        to_number=number(to.get_secret_value()),
        base_url=base,
        secret=settings.pii_hash_key.get_secret_value(),
        per_day=settings.voice_calls_per_day,
        now=now,
    )
