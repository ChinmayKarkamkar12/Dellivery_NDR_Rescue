import json

import pytest
from fastapi import FastAPI

from app.core.settings import Settings
from app.main import create_app
from tests.conftest import ClientFactory


async def test_healthz(app: FastAPI, client_for: ClientFactory) -> None:
    async with client_for(app) as client:
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_request_id_is_kept_when_safe(app: FastAPI, client_for: ClientFactory) -> None:
    async with client_for(app) as client:
        response = await client.get("/healthz", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"


@pytest.mark.parametrize("bad", ["has space", "x" * 65, '{"a":1}'])
async def test_unsafe_request_id_is_replaced(
    app: FastAPI, client_for: ClientFactory, bad: str
) -> None:
    async with client_for(app) as client:
        response = await client.get("/healthz", headers={"X-Request-ID": bad})
    assert len(response.headers["X-Request-ID"]) == 32


# The log tests create the app in the test body: logging binds to stdout at creation, and
# pytest replaces stdout between fixture setup and the test.
async def test_access_log_is_json_without_raw_path(
    settings: Settings, client_for: ClientFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    app = create_app(settings)

    @app.get("/things/{thing_id}")
    async def thing(thing_id: str) -> None: ...

    async with client_for(app) as client:
        await client.get("/things/AWB123?phone=9876543210", headers={"X-Request-ID": "rid-1"})

    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines()]
    entry = next(line for line in lines if line["event"] == "request")
    assert entry["route"] == "/things/{thing_id}"
    assert entry["request_id"] == "rid-1"
    assert entry["status"] == 200
    assert "AWB123" not in out
    assert "9876543210" not in out


async def test_unhandled_error_returns_generic_500_with_request_id(
    settings: Settings, client_for: ClientFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    app = create_app(settings)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("internal detail")

    async with client_for(app) as client:
        response = await client.get("/boom", headers={"X-Request-ID": "rid-2"})

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "rid-2"
    assert "internal detail" not in response.text
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    failed = next(e for e in events if e["event"] == "request_failed")
    assert failed["request_id"] == "rid-2"
    assert "RuntimeError" in failed["exception"]
