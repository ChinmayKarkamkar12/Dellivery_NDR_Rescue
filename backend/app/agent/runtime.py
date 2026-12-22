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
from app.workers.outbox import OutboxProcessor
from app.workers.reminders import ReminderSweeper


@dataclass(frozen=True)
class Runtime:
    orchestrator: Orchestrator
    outbox: OutboxProcessor
    clients: TmsClients
    reminders: ReminderSweeper
    chat: ChatService


@asynccontextmanager
async def build_runtime(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: PiiCipher,
    *,
    tms_transport: httpx.AsyncBaseTransport | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AsyncIterator[Runtime]:
    """`tms_transport` and `now` are for tests: a fake TMS and a fixed clock."""
    async with (
        create_http_client(settings.tms_base_url, tms_transport) as tms_http,
        httpx.AsyncClient(follow_redirects=False) as llm_http,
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
        reminders = ReminderSweeper(
            sessions, orchestrator, interval_s=settings.reminder_sweep_s, now=now
        )
        demo_key = (
            settings.tms_api_key.get_secret_value()
            if settings.demo_chat_enabled and settings.tms_api_key is not None
            else None
        )
        chat = ChatService(sessions, cipher, orchestrator, clients, demo_key, now=now)
        yield Runtime(orchestrator, outbox, clients, reminders, chat)
