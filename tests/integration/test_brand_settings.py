"""Settings changed in the console reach the next conversation, with no restart."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.settings import Settings
from app.db.models import Brand
from app.main import create_app
from tests.conftest import ClientFactory
from tests.factories import ndr_event
from tests.fake_tms import FakeTms
from tests.integration.test_eval_hooks import NOW, Hooks, eval_settings

PASSWORD = "brand-test-password"


@pytest.fixture
async def hooks(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> AsyncIterator[Hooks]:
    tms = FakeTms(0, now=lambda: NOW)
    app = create_app(
        eval_settings(settings, committed_url).model_copy(
            update={"console_password": SecretStr(PASSWORD)}
        ),
        tms_transport=httpx.ASGITransport(app=tms.app),
        now=lambda: NOW,
    )
    async with client_for(app) as client:
        yield Hooks(client, tms, committed_url)


def cod_ndr(hooks: Hooks, brand: str, language: str = "en") -> str:
    # The test database is shared, so the number and the brand are this test's own.
    number = uuid.uuid4().int % 10**8
    event = ndr_event(
        len(hooks.tms.ndrs) + 1,
        awb=f"BRAND{number:08d}",
        brand=brand,
        reason_code="COD_NOT_READY",
        customer={"name": "Asha Testname", "phone": f"97{number:08d}",
                  "preferred_language": language},
    ).model_dump(mode="json")  # fmt: skip
    hooks.tms.ndrs.append(event)
    hooks.tms._add_shipment(event)
    return str(event["awb"])


async def brand_id(db_url: str, name: str) -> int:
    engine = create_async_engine(db_url, poolclass=NullPool)
    async with AsyncSession(engine) as session:
        found = (await session.scalars(select(Brand.id).where(Brand.name == name))).one()
    await engine.dispose()
    return found


async def test_two_brands_talk_differently(hooks: Hooks) -> None:
    plain, strict = f"Plain {uuid.uuid4().hex[:6]}", f"Strict {uuid.uuid4().hex[:6]}"
    _, [before] = await hooks.start(cod_ndr(hooks, strict))
    assert "pay online" in before
    signed = await hooks.client.post(
        "/api/console/login", json={"user": "ops", "password": PASSWORD}
    )
    assert signed.status_code == 200
    target = await brand_id(hooks._db_url, strict)

    saved = await hooks.client.put(
        f"/api/console/brand-settings/{target}",
        json={"tone": "formal", "optional_actions": ["rto"], "languages": ["en"],
              "display_name": "Strict Store", "max_reattempt_days": 2},
    )  # fmt: skip
    assert saved.status_code == 200, saved.text

    conversation, [opener] = await hooks.start(cod_ndr(hooks, strict, "ta"))
    _, [other] = await hooks.start(cod_ndr(hooks, plain, "ta"))
    assert opener.startswith("Dear customer, this is Dellivery regarding your Strict Store order")
    assert "online" not in opener
    assert "ஆன்லைனில்" in other  # the other brand is untouched
    [refused] = await hooks.say(conversation, "I'll pay online")
    assert refused.startswith("Sorry, that isn't available for this order.")
    [days] = await hooks.say(conversation, "please deliver it again")
    assert "25/12" not in days  # two days ahead, not three
    assert hooks.tms.writes == []

    changes = (await hooks.client.get(f"/api/console/brand-settings/{target}/changes")).json()
    [change] = changes["changes"]
    assert (change["by"], change["before"]["tone"], change["after"]["tone"]) == (
        "ops",
        "friendly",
        "formal",
    )


@pytest.mark.parametrize(
    "body",
    [
        {"languages": ["ta"]},
        {"optional_actions": ["reattempt"]},
        {"max_reattempt_days": 4},
        {"display_name": "x{brand}"},
        {"name": "Renamed"},
    ],
)
async def test_settings_that_would_break_a_conversation_are_refused(
    hooks: Hooks, body: dict[str, object]
) -> None:
    await hooks.client.post("/api/console/login", json={"user": "ops", "password": PASSWORD})

    response = await hooks.client.put("/api/console/brand-settings/1", json=body)

    assert response.status_code == 422


async def test_settings_need_a_sign_in(hooks: Hooks) -> None:
    assert (await hooks.client.get("/api/console/brand-settings")).status_code == 401
    assert (await hooks.client.put("/api/console/brand-settings/1", json={})).status_code == 401
