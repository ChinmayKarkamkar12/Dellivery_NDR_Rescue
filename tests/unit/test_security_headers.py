import httpx
import pytest

from app.core.settings import Settings
from app.main import create_app
from tests.conftest import ClientFactory


@pytest.mark.parametrize("path", ["/healthz", "/api/nothing"])
async def test_every_response_carries_the_security_headers(
    settings: Settings, client_for: ClientFactory, path: str
) -> None:
    async with client_for(create_app(settings)) as client:
        response: httpx.Response = await client.get(path)

    headers = response.headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"  # chat links carry a token
    assert "max-age=" in headers["Strict-Transport-Security"]
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert "Access-Control-Allow-Origin" not in headers
