"""A throwaway database and Redis db for a replay, and the settings to use them."""

import asyncio
import secrets
from collections.abc import Iterator
from contextlib import contextmanager

from alembic import command
from cryptography.fernet import Fernet
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import make_url

from app.core.settings import Environment, Settings
from tests.conftest import database_url
from tests.integration.conftest import _recreate, alembic_config

DATABASE = "ndr_eval"
REDIS = "redis://127.0.0.1:6379/3"  # its own, emptied before each run


async def _empty_redis() -> None:
    client = Redis.from_url(REDIS)
    await client.flushdb()
    await client.aclose()


@contextmanager
def sandbox_settings(llm: bool = False) -> Iterator[Settings]:
    """With `llm`, model keys and models come from the environment (.env); otherwise the rules
    read every message, which is free and repeatable."""
    url = make_url(database_url()).set(database=DATABASE).render_as_string(hide_password=False)
    own = {
        "env": Environment.TEST,
        "database_url": SecretStr(url),
        "redis_url": SecretStr(REDIS),
        "pii_encryption_key": SecretStr(Fernet.generate_key().decode()),
        "pii_hash_key": SecretStr(secrets.token_hex(24)),
        "eval_hooks_enabled": True,
        "tms_base_url": "http://fake-tms",
    }
    if not llm:
        own |= {"gemini_api_keys": None, "openrouter_api_keys": None}
    settings = Settings(**own)  # type: ignore[arg-type]
    asyncio.run(_recreate(DATABASE, create=True))
    asyncio.run(_empty_redis())
    command.upgrade(alembic_config(url), "head")
    try:
        yield settings
    finally:
        asyncio.run(_recreate(DATABASE, create=False))
