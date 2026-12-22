"""The API serves the built frontend: files as they are, page paths as index.html."""

from pathlib import Path

import pytest

from app.core.settings import Settings
from app.main import create_app
from tests.conftest import ClientFactory

INDEX = "<!doctype html><title>NDR Rescue</title>"


@pytest.fixture
def build(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    (dist / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside the build", encoding="utf-8")
    return dist


@pytest.fixture
def site(settings: Settings, build: Path) -> Settings:
    return settings.model_copy(update={"frontend_dir": build})


@pytest.mark.parametrize("path", ["/", "/chat", "/chat/abc.def", "/console/live"])
async def test_page_paths_get_the_app(site: Settings, client_for: ClientFactory, path: str) -> None:
    async with client_for(create_app(site)) as client:
        response = await client.get(path)
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"


async def test_hashed_assets_are_cached_for_good(site: Settings, client_for: ClientFactory) -> None:
    async with client_for(create_app(site)) as client:
        asset = await client.get("/assets/index-abc123.js")
        icon = await client.get("/favicon.svg")
    assert asset.text == "console.log(1)"
    assert "immutable" in asset.headers["cache-control"]
    assert icon.text == "<svg/>"
    assert icon.headers["cache-control"] == "no-cache"


async def test_a_missing_asset_is_a_404_not_the_page(
    site: Settings, client_for: ClientFactory
) -> None:
    async with client_for(create_app(site)) as client:
        response = await client.get("/assets/index-old999.js")
    assert response.status_code == 404


@pytest.mark.parametrize("path", ["/api/nope", "/api", "/api/chat/x/y/z"])
async def test_unknown_api_paths_stay_json_404s(
    site: Settings, client_for: ClientFactory, path: str
) -> None:
    async with client_for(create_app(site)) as client:
        response = await client.get(path)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize(
    "path", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"]
)
async def test_nothing_outside_the_build_is_served(
    site: Settings, client_for: ClientFactory, path: str
) -> None:
    async with client_for(create_app(site)) as client:
        response = await client.get(path)
    assert "outside the build" not in response.text


async def test_the_api_still_wins(site: Settings, client_for: ClientFactory) -> None:
    async with client_for(create_app(site)) as client:
        response = await client.get("/healthz")
    assert response.json() == {"status": "ok"}


async def test_without_a_build_page_paths_are_404(
    settings: Settings, client_for: ClientFactory
) -> None:
    async with client_for(create_app(settings)) as client:
        response = await client.get("/chat")
    assert response.status_code == 404


def test_a_build_without_index_fails_at_start(settings: Settings, tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match=r"no index\.html"):
        create_app(settings.model_copy(update={"frontend_dir": tmp_path}))
