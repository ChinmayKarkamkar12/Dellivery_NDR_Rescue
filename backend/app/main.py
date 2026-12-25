"""Application factory. Run with: uvicorn app.main:create_app --factory"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI

from app.agent.runtime import build_runtime
from app.api import chat, console, health, ops, voice, webhooks
from app.api import eval as eval_hooks
from app.api.frontend import mount_frontend
from app.console.takeover import TakeoverService
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.redis import create_redis
from app.core.security import ChatLinks, ConsoleSessions, PiiCipher
from app.core.settings import Environment, Settings, get_settings
from app.workers.__main__ import background_jobs

logger = get_logger(__name__)


RESTART_AFTER_S = 30.0


async def keep_running(name: str, start: Callable[[], Awaitable[None]]) -> None:
    """Runs a background job until cancelled, restarting it after a crash. In the web
    process nothing else would notice a job that died: the site would stay up without it."""
    while True:
        try:
            await start()
            logger.error("background_job_stopped", job=name)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("background_job_crashed", job=name)
        await asyncio.sleep(RESTART_AFTER_S)


def create_app(
    settings: Settings | None = None,
    *,
    tms_transport: httpx.AsyncBaseTransport | None = None,
    voice_transport: httpx.AsyncBaseTransport | None = None,
    now: Callable[[], datetime] | None = None,
) -> FastAPI:
    """`tms_transport`, `voice_transport` and `now` are for tests only."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Both connect lazily, so the app still starts while a dependency is down.
        app.state.engine = create_engine(settings)
        app.state.sessions = create_session_factory(app.state.engine)
        app.state.redis = create_redis(settings)
        try:
            async with build_runtime(
                settings,
                app.state.sessions,
                app.state.redis,
                app.state.cipher,
                tms_transport=tms_transport,
                voice_transport=voice_transport,
                now=now or (lambda: datetime.now(UTC)),
            ) as runtime:
                app.state.orchestrator = runtime.orchestrator
                app.state.reminders = runtime.reminders
                app.state.chat = runtime.chat
                app.state.voice = runtime.voice
                app.state.takeovers = TakeoverService(
                    app.state.sessions,
                    app.state.cipher,
                    settings.reminder_delay_s,
                    now=now or (lambda: datetime.now(UTC)),
                )
                jobs: list[asyncio.Task[None]] = []
                if settings.worker_in_web:
                    for name, start in background_jobs(
                        settings, runtime, app.state.sessions, app.state.redis, app.state.cipher
                    ).items():
                        jobs.append(asyncio.create_task(keep_running(name, start), name=name))
                    logger.info("worker_started", where="web", jobs=len(jobs))
                app.state.background_jobs = jobs
                try:
                    yield
                finally:
                    for task in jobs:
                        task.cancel()
                    for task in jobs:
                        with contextlib.suppress(asyncio.CancelledError):
                            await task
        finally:
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    docs_enabled = settings.env is not Environment.PRODUCTION
    app = FastAPI(
        title="NDR Rescue",
        lifespan=lifespan,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = settings
    app.state.cipher = PiiCipher.from_settings(settings)
    app.state.links = ChatLinks.from_settings(settings)
    app.state.console_sessions = ConsoleSessions.from_settings(settings)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)
    app.include_router(webhooks.router)
    app.include_router(chat.router)
    if settings.twilio_auth_token is not None:
        app.include_router(voice.router)
    if settings.eval_hooks_enabled:
        app.include_router(eval_hooks.router)
    if settings.console_password is not None:
        app.include_router(console.public)
        app.include_router(console.router)
    if settings.admin_token is not None:
        app.include_router(ops.router)
    if settings.frontend_dir is not None:
        mount_frontend(app, settings.frontend_dir)
    return app
