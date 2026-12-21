"""The background process. Run with: python -m app.workers"""

import asyncio
import contextlib
import signal

from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging, get_logger
from app.core.redis import create_redis
from app.core.security import PiiCipher
from app.core.settings import Settings, get_settings
from app.tms.breaker import CircuitBreaker
from app.tms.client import TmsClient, create_http_client
from app.tms.limiter import RateLimiter
from app.tms.sync import NdrFeed
from app.workers.poller import NdrPoller
from app.workers.wake import WakeSignal

logger = get_logger(__name__)


async def run_worker(settings: Settings) -> None:
    """Runs until cancelled."""
    if settings.tms_api_key is None:
        # Stay up, so the rest of the stack works without a key.
        logger.warning("ndr_polling_off", reason="TMS_API_KEY is not set")
        await asyncio.Event().wait()
        return
    api_key = settings.tms_api_key.get_secret_value()
    cipher = PiiCipher.from_settings(settings)
    ref = cipher.api_key_hash(api_key)
    engine = create_engine(settings)
    redis = create_redis(settings)
    try:
        async with create_http_client(settings.tms_base_url) as http:
            client = TmsClient(http, api_key, RateLimiter(redis, ref), CircuitBreaker())
            poller = NdrPoller(
                NdrFeed(client, redis, ref),
                WakeSignal(redis, ref),
                create_session_factory(engine),
                cipher,
                api_key,
            )
            logger.info("worker_started")
            await poller.run()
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
