import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.security import PiiCipher
from app.db.repositories import TmsAccountRepository
from tests.conftest import database_url

ROOT = Path(__file__).resolve().parents[2]


def alembic_config(url: str) -> Config:
    config = Config(ROOT / "alembic.ini")
    config.set_main_option("script_location", str(ROOT / "backend" / "migrations"))
    config.attributes["url"] = url
    return config


async def _recreate(name: str, create: bool) -> None:
    engine = create_async_engine(database_url(), isolation_level="AUTOCOMMIT", poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        if create:
            await connection.execute(text(f"CREATE DATABASE {name}"))
    await engine.dispose()


def temporary_database(name: str) -> Iterator[str]:
    """An empty database that never touches the developer's own data."""
    asyncio.run(_recreate(name, create=True))
    url = make_url(database_url()).set(database=name)
    yield url.render_as_string(hide_password=False)
    asyncio.run(_recreate(name, create=False))


@pytest.fixture(scope="session")
def migrated_url() -> Iterator[str]:
    for url in temporary_database("ndr_test"):
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture(scope="session")
def committed_url() -> Iterator[str]:
    """For tests that really commit, such as the app end to end. The `session` fixture's
    database rolls back after each test, and its tests expect it empty; this one keeps rows,
    so tests here use unique keys and AWBs."""
    for url in temporary_database("ndr_test_committed"):
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture
def empty_url() -> Iterator[str]:
    yield from temporary_database("ndr_test_migrations")


@pytest.fixture
async def session(migrated_url: str) -> AsyncIterator[AsyncSession]:
    """Everything a test does, commits included, is rolled back afterwards."""
    engine = create_async_engine(migrated_url, poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        async with AsyncSession(
            connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            yield session
        await transaction.rollback()
    await engine.dispose()


@pytest.fixture
async def account(session: AsyncSession, cipher: PiiCipher) -> int:
    return await TmsAccountRepository(session, cipher).get_or_create("key-1", "Test")
