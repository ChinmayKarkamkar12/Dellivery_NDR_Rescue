"""Servers for the browser tests: the fake TMS, and the app wired to it on its own database.

    uv run python -m tests.e2e_stack fake-tms --port 9100
    uv run python -m tests.e2e_stack app --port 8100 --tms http://127.0.0.1:9100

The app gets a fresh `ndr_e2e` database each start, fresh keys, demo chats on, and no LLM, so
the browser tests never touch real data, the real TMS or a real LLM. Playwright starts both.
"""

import argparse
import asyncio
import secrets
from functools import partial

import uvicorn
from alembic import command
from cryptography.fernet import Fernet
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import make_url

from app.core.settings import Environment, Settings
from app.main import create_app
from app.tms import registry
from app.tms.limiter import LimiterConfig, RateLimiter
from tests.conftest import database_url
from tests.fake_tms import FakeTms
from tests.integration.conftest import _recreate, alembic_config

DATABASE = "ndr_e2e"
REDIS = "redis://127.0.0.1:6379/2"  # its own database, emptied at each start


def app_settings(tms_url: str) -> Settings:
    url = make_url(database_url()).set(database=DATABASE).render_as_string(hide_password=False)
    return Settings(
        env=Environment.LOCAL,
        database_url=SecretStr(url),
        redis_url=SecretStr(REDIS),
        pii_encryption_key=SecretStr(Fernet.generate_key().decode()),
        pii_hash_key=SecretStr(secrets.token_hex(24)),
        tms_base_url=tms_url,
        tms_api_key=SecretStr("e2e-key"),
        demo_chat_enabled=True,
        console_password=SecretStr("e2e-console-password"),
        gemini_api_keys=None,
        openrouter_api_keys=None,
    )


async def _empty_redis() -> None:
    client = Redis.from_url(REDIS)
    await client.flushdb()
    await client.aclose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("server", choices=["fake-tms", "app"])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--tms", default="http://127.0.0.1:9100")
    # For scripts/load_test.py: eval hooks on, and the app's real pacing of TMS calls.
    parser.add_argument("--load-test", action="store_true")
    args = parser.parse_args()
    if args.server == "fake-tms":
        uvicorn.run(FakeTms(0).app, host="127.0.0.1", port=args.port, log_level="warning")
        return
    settings = app_settings(args.tms)
    # The browser tests start many chats at once. The app's own 30-a-minute pacing would make
    # them queue; it has its own tests, and the fake TMS has no limit.
    if args.load_test:
        # The outbox and reminders run in the app, as deployed. No key: no NDR polling.
        settings = settings.model_copy(
            update={"eval_hooks_enabled": True, "worker_in_web": True, "tms_api_key": None}
        )
    else:
        registry.RateLimiter = partial(RateLimiter, config=LimiterConfig(limit=1000))  # type: ignore[attr-defined, assignment]
    asyncio.run(_recreate(DATABASE, create=True))
    asyncio.run(_empty_redis())
    command.upgrade(alembic_config(settings.database_url.get_secret_value()), "head")
    uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
