"""Needs real Postgres and Redis: docker compose up -d postgres redis"""

import pytest
from pydantic import SecretStr

from app.core.settings import Settings
from app.main import create_app
from tests.conftest import ClientFactory


async def test_ready_when_dependencies_are_up(
    settings: Settings, client_for: ClientFactory
) -> None:
    async with client_for(create_app(settings)) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


@pytest.mark.parametrize(
    ("override", "down", "up"),
    [
        ({"database_url": "postgresql+asyncpg://u:p@127.0.0.1:1/x"}, "database", "redis"),
        ({"redis_url": "redis://127.0.0.1:1/0"}, "redis", "database"),
    ],
)
async def test_503_names_the_dependency_that_is_down(
    settings: Settings, client_for: ClientFactory, override: dict[str, str], down: str, up: str
) -> None:
    broken = settings.model_copy(update={k: SecretStr(v) for k, v in override.items()})
    async with client_for(create_app(broken)) as client:
        ready = await client.get("/readyz")
        alive = await client.get("/healthz")
    assert ready.status_code == 503
    assert ready.json() == {"status": "unavailable", "checks": {down: "unavailable", up: "ok"}}
    assert alive.status_code == 200
