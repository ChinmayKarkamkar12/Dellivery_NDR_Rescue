import asyncio

from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.conftest import alembic_config

LEFTOVERS = """
    SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND relname NOT LIKE 'alembic_version%'
    UNION ALL
    SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public'
"""


async def leftovers(url: str) -> list[str]:
    engine = create_async_engine(url)
    async with engine.connect() as connection:
        found = list(await connection.scalars(text(LEFTOVERS)))
    await engine.dispose()
    return found


def test_migrations_go_up_down_and_up_again(empty_url: str) -> None:
    config = alembic_config(empty_url)
    command.upgrade(config, "head")
    assert asyncio.run(leftovers(empty_url))
    command.downgrade(config, "base")
    assert asyncio.run(leftovers(empty_url)) == []
    command.upgrade(config, "head")


def test_models_match_migrations(migrated_url: str) -> None:
    command.check(alembic_config(migrated_url))  # raises if a migration is missing
