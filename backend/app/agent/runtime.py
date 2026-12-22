"""Builds the conversation engine and its parts, for the web process and the worker alike."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.extraction import Extractor
from app.agent.orchestrator import Orchestrator
from app.core.security import PiiCipher
from app.core.settings import Settings, split_list
from app.llm.factory import build_router
from app.tms.client import create_http_client
from app.tms.registry import TmsClients
from app.workers.outbox import OutboxProcessor


@dataclass(frozen=True)
class Runtime:
    orchestrator: Orchestrator
    outbox: OutboxProcessor
    clients: TmsClients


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
        orchestrator = Orchestrator(
            sessions, redis, cipher, Extractor(router), clients, outbox, now=now
        )
        yield Runtime(orchestrator, outbox, clients)
