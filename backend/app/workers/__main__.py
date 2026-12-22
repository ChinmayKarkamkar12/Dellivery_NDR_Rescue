"""The background process. Run with: python -m app.workers"""

import asyncio
import contextlib
import signal
from collections.abc import Callable, Coroutine
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.runtime import Runtime, build_runtime
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging, get_logger
from app.core.redis import create_redis
from app.core.security import PiiCipher
from app.core.settings import Settings, get_settings
from app.tms.sync import NdrFeed
from app.workers.poller import NdrPoller
from app.workers.wake import WakeSignal

logger = get_logger(__name__)


def background_jobs(
    settings: Settings,
    runtime: Runtime,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: PiiCipher,
) -> dict[str, Callable[[], Coroutine[Any, Any, None]]]:
    """The outbox and reminders always, NDR polling when there is a TMS key. Each value
    starts its job afresh, so a supervisor can restart one."""
    jobs: dict[str, Callable[[], Coroutine[Any, Any, None]]] = {
        "outbox": runtime.outbox.run,
        "reminders": runtime.reminders.run,
    }
    if settings.tms_api_key is None:
        logger.warning("ndr_polling_off", reason="TMS_API_KEY is not set")
        return jobs
    api_key = settings.tms_api_key.get_secret_value()
    ref = cipher.api_key_hash(api_key)
    poller = NdrPoller(
        NdrFeed(runtime.clients.for_key(api_key), redis, ref),
        WakeSignal(redis, ref),
        sessions,
        cipher,
        api_key,
    )
    jobs["ndr_poller"] = poller.run
    return jobs


async def run_worker(settings: Settings) -> None:
    """Runs until cancelled."""
    cipher = PiiCipher.from_settings(settings)
    engine = create_engine(settings)
    redis = create_redis(settings)
    sessions = create_session_factory(engine)
    try:
        async with build_runtime(settings, sessions, redis, cipher) as runtime:
            jobs = background_jobs(settings, runtime, sessions, redis, cipher)
            logger.info("worker_started")
            async with asyncio.TaskGroup() as group:
                for name, start in jobs.items():
                    group.create_task(start(), name=name)
    finally:
        await redis.aclose()
        await engine.dispose()
        logger.info("worker_stopped")


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    worker = asyncio.create_task(run_worker(settings))
    # Windows has no signal handlers in asyncio. Ctrl+C still works there.
    with contextlib.suppress(NotImplementedError):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, worker.cancel)
    with contextlib.suppress(asyncio.CancelledError):
        await worker


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
