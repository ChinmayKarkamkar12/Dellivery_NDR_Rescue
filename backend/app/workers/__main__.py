"""The background process. Run with: python -m app.workers"""

import asyncio
import contextlib
import signal

from app.agent.runtime import build_runtime
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging, get_logger
from app.core.redis import create_redis
from app.core.security import PiiCipher
from app.core.settings import Settings, get_settings
from app.tms.sync import NdrFeed
from app.workers.poller import NdrPoller
from app.workers.wake import WakeSignal

logger = get_logger(__name__)


async def run_worker(settings: Settings) -> None:
    """Runs until cancelled: the outbox and reminders always, NDR polling with a TMS key."""
    cipher = PiiCipher.from_settings(settings)
    engine = create_engine(settings)
    redis = create_redis(settings)
    sessions = create_session_factory(engine)
    try:
        async with build_runtime(settings, sessions, redis, cipher) as runtime:
            tasks = [runtime.outbox.run(), runtime.reminders.run()]
            if settings.tms_api_key is None:
                logger.warning("ndr_polling_off", reason="TMS_API_KEY is not set")
            else:
                api_key = settings.tms_api_key.get_secret_value()
                ref = cipher.api_key_hash(api_key)
                poller = NdrPoller(
                    NdrFeed(runtime.clients.for_key(api_key), redis, ref),
                    WakeSignal(redis, ref),
                    sessions,
                    cipher,
                    api_key,
                )
                tasks.append(poller.run())
            logger.info("worker_started")
            async with asyncio.TaskGroup() as group:
                for task in tasks:
                    group.create_task(task)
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
