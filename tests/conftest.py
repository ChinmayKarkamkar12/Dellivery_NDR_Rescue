import os
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis

from app.core.redis import create_redis
from app.core.security import PiiCipher
from app.core.settings import Environment, Settings
from app.main import create_app

ClientFactory = Callable[[FastAPI], AbstractAsyncContextManager[httpx.AsyncClient]]


def database_url() -> str:
    return os.getenv(
        "TEST_DATABASE_URL", "postgresql+asyncpg://ndr:ndr_local_only@127.0.0.1:5432/ndr"
    )


@pytest.fixture
def settings() -> Settings:
    return Settings(
        env=Environment.TEST,
        database_url=SecretStr(database_url()),
        redis_url=SecretStr(os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6379/1")),
        pii_encryption_key=SecretStr(Fernet.generate_key().decode()),
        pii_hash_key=SecretStr("test-hash-key-that-is-long-enough-1234"),
        # Never a real LLM in tests, whatever .env holds.
        gemini_api_keys=None,
        openrouter_api_keys=None,
    )


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    """Real Redis. Tests use random key names, so they don't affect each other."""
    client = create_redis(settings)
    yield client
    await client.aclose()


@pytest.fixture
def cipher(settings: Settings) -> PiiCipher:
    return PiiCipher.from_settings(settings)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client_for() -> ClientFactory:
    @asynccontextmanager
    async def make(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            yield client

    return make
