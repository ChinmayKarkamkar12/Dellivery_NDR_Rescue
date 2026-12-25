"""The real phone call: placed once after silence, always to the configured number, and able
to book only what the chat would. A fake Twilio, real Postgres and Redis, the fake TMS."""

import re
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from html import unescape
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.settings import Settings
from app.db.enums import ConversationState, TimelineEventType
from app.db.models import Conversation, Shipment, TimelineEvent
from app.main import create_app
from tests.conftest import ClientFactory
from tests.fake_tms import FakeTms
from tests.integration.test_eval_hooks import NOW, Hooks, eval_settings

ADMIN = "t" * 40
TWILIO_TOKEN = "twilio-test-token"
BASE = "https://ndr.example"
OWN_PHONE = "+919000000000"
PASSWORD = "console-password"
DELAY = 60


class FakeTwilio:
    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []
        self.fail = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.fail:
            return httpx.Response(
                400, json={"code": 21219, "message": "The number +91 90000 00000 is unverified."}
            )
        self.calls.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        return httpx.Response(201, json={"sid": "CA1"})


class Clock:
    def __init__(self) -> None:
        self.at = NOW

    def __call__(self) -> Any:
        return self.at


class Voice(Hooks):
    def __init__(
        self,
        client: httpx.AsyncClient,
        tms: FakeTms,
        db_url: str,
        clock: Clock,
        twilio: FakeTwilio,
    ) -> None:
        super().__init__(client, tms, db_url)
        self.clock = clock
        self.twilio = twilio

    async def silent(self, reason: str = "CUSTOMER_NOT_REACHABLE") -> str:
        """A conversation nobody answered: opener, reminder, then NO_RESPONSE."""
        conversation_id, _ = await self.start(self.ndr(reason, "en"))
        await self.fall_silent()
        return conversation_id

    async def fall_silent(self) -> None:
        for _ in range(2):
            self.clock.at += timedelta(seconds=DELAY + 1)
            response = await self.client.post(
                "/api/admin/reminders/sweep", headers={"Authorization": f"Bearer {ADMIN}"}
            )
            assert response.status_code == 200, response.text

    def calls_for(self, conversation_id: str) -> list[dict[str, str]]:
        return [c for c in self.twilio.calls if f"/{conversation_id}/" in c["Url"]]

    async def webhook(self, url: str, digits: str | None = None) -> httpx.Response:
        """What Twilio does: a form POST to the address it was given."""
        fields = {"CallSid": "CA1"} | ({"Digits": digits} if digits is not None else {})
        parts = urlsplit(url)
        return await self.client.post(
            f"{parts.path}?{parts.query}" if parts.query else parts.path, data=fields
        )

    def script_url(self, conversation_id: str) -> str:
        return self.calls_for(conversation_id)[-1]["Url"]

    async def run(self, statement: Any) -> Any:
        engine = create_async_engine(self._db_url, poolclass=NullPool)
        async with AsyncSession(engine) as session, session.begin():
            result = await session.execute(statement)
            rows = list(result.scalars()) if statement.is_select else []
        await engine.dispose()
        return rows

    async def events(self, conversation_id: str) -> list[TimelineEventType]:
        found: list[TimelineEventType] = await self.run(
            select(TimelineEvent.type)
            .where(TimelineEvent.conversation_id == uuid.UUID(conversation_id))
            .order_by(TimelineEvent.id)
        )
        return found


def action_url(twiml: str) -> str:
    found = re.search(r'action="([^"]+)"', twiml)
    assert found, twiml
    return unescape(found[1])


def configured(settings: Settings, db_url: str, **extra: Any) -> Settings:
    return eval_settings(settings, db_url).model_copy(
        update={
            "admin_token": SecretStr(ADMIN),
            "console_password": SecretStr(PASSWORD),
            "reminder_delay_s": DELAY,
            "twilio_account_sid": "AC123",
            "twilio_auth_token": SecretStr(TWILIO_TOKEN),
            "twilio_from_number": "+15550000000",
            "voice_call_to": SecretStr("+91 90000 00000"),
            "public_base_url": BASE,
            # The test database is shared, so the daily limit counts other tests' calls.
            "voice_calls_per_day": 1_000_000,
        }
        | extra
    )


@pytest.fixture
def overrides() -> dict[str, Any]:
    return {}


@pytest.fixture
async def voice(
    settings: Settings,
    committed_url: str,
    client_for: ClientFactory,
    overrides: dict[str, Any],
) -> AsyncIterator[Voice]:
    clock, twilio = Clock(), FakeTwilio()
    tms = FakeTms(0, now=clock)
    app = create_app(
        configured(settings, committed_url, **overrides),
        tms_transport=httpx.ASGITransport(app=tms.app),
        voice_transport=httpx.MockTransport(twilio.handle),
        now=clock,
    )
    async with client_for(app) as client:
        yield Voice(client, tms, committed_url, clock, twilio)


async def test_silence_places_one_call_to_the_configured_number(voice: Voice) -> None:
    conversation_id = await voice.silent()
    await voice.fall_silent()  # further sweeps must not call again

    [call] = voice.calls_for(conversation_id)
    assert set(call) == {"To", "From", "Url"}  # a trial account refuses anything else
    assert call["To"] == OWN_PHONE  # never the number on the shipment
    assert call["Url"].startswith(f"{BASE}/api/voice/{conversation_id}/")
    assert TimelineEventType.VOICE_CALL in await voice.events(conversation_id)


async def test_keys_on_the_call_book_one_reattempt_after_a_read_back(voice: Voice) -> None:
    conversation_id = await voice.silent()
    url = voice.script_url(conversation_id)

    menu = (await voice.webhook(url)).text
    assert "<Gather" in menu and "press 1" in menu

    read_back = (await voice.webhook(action_url(menu), digits="1")).text
    conversation, _ = await voice.conversation(conversation_id)
    assert conversation.state is ConversationState.CONFIRMING
    assert voice.tms.writes == []  # nothing is booked before the yes

    done = (await voice.webhook(action_url(read_back), digits="1")).text
    conversation, _ = await voice.conversation(conversation_id)
    assert conversation.state is ConversationState.RESOLVED, done
    assert len(voice.tms.writes) == 1
    assert "<Hangup/>" in done


async def test_a_key_for_an_old_question_only_repeats_the_new_one(voice: Voice) -> None:
    conversation_id = await voice.silent()
    menu = (await voice.webhook(voice.script_url(conversation_id))).text
    await voice.say(conversation_id, "tomorrow evening")  # answered in the chat meanwhile

    again = (await voice.webhook(action_url(menu), digits="1")).text

    assert "<Gather" in again
    assert voice.tms.writes == []  # "1" would have meant yes to a read-back they never heard


async def test_the_script_needs_this_calls_pass(voice: Voice) -> None:
    conversation_id = await voice.silent()
    other = await voice.silent()
    url = voice.script_url(conversation_id)
    ticket = url.rsplit("/", 1)[1]

    forged = [
        url[:-1] + ("0" if url[-1] != "0" else "1"),
        f"{BASE}/api/voice/{other}/{ticket}",  # another conversation's pass
        f"{BASE}/api/voice/{conversation_id}/9999999999.{ticket.split('.')[1]}",
    ]
    for address in forged:
        assert (await voice.webhook(address)).status_code == 403, address

    voice.clock.at += timedelta(minutes=16)
    assert (await voice.webhook(url)).status_code == 403  # expired


async def test_no_call_after_an_opt_out(voice: Voice) -> None:
    conversation_id, _ = await voice.start(voice.ndr("CUSTOMER_NOT_REACHABLE", "en"))
    await voice.run(
        update(Shipment)
        .where(
            Shipment.id
            == select(Conversation.shipment_id)
            .where(Conversation.id == uuid.UUID(conversation_id))
            .scalar_subquery()
        )
        .values(opted_out_at=NOW)
    )
    assert await console_call(voice, conversation_id) == "not_allowed"
    assert voice.calls_for(conversation_id) == []


async def console_call(voice: Voice, conversation_id: str) -> str:
    login = await voice.client.post(
        "/api/console/login", json={"user": "ops", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    response = await voice.client.post(f"/api/console/conversations/{conversation_id}/call")
    assert response.status_code == 200, response.text
    return str(response.json()["result"])


async def test_the_console_calls_once_and_needs_a_login(voice: Voice) -> None:
    conversation_id, _ = await voice.start(voice.ndr("CUSTOMER_NOT_REACHABLE", "en"))
    path = f"/api/console/conversations/{conversation_id}/call"
    assert (await voice.client.post(path)).status_code == 401

    assert await console_call(voice, conversation_id) == "called"
    assert await console_call(voice, conversation_id) == "already_called"
    assert len(voice.calls_for(conversation_id)) == 1


async def test_a_refused_call_is_recorded_and_can_be_tried_again(voice: Voice) -> None:
    conversation_id, _ = await voice.start(voice.ndr("CUSTOMER_NOT_REACHABLE", "en"))
    voice.twilio.fail = True
    assert await console_call(voice, conversation_id) == "failed"
    [error] = await voice.run(
        select(TimelineEvent.data).where(
            TimelineEvent.conversation_id == uuid.UUID(conversation_id),
            TimelineEvent.type == TimelineEventType.VOICE_CALL_FAILED,
        )
    )
    assert error == {"error": "http_400_code_21219: The number [number] is unverified."}

    voice.twilio.fail = False
    assert await console_call(voice, conversation_id) == "called"


async def test_no_automatic_call_at_night(voice: Voice) -> None:
    voice.clock.at = NOW + timedelta(hours=12)  # 22:30 IST
    conversation_id = await voice.silent()

    assert voice.calls_for(conversation_id) == []
    conversation, _ = await voice.conversation(conversation_id)
    assert conversation.state is ConversationState.NO_RESPONSE


@pytest.mark.parametrize("overrides", [{"voice_calls_per_day": 0}])
async def test_the_daily_limit_stops_calls(voice: Voice) -> None:
    conversation_id = await voice.silent()
    assert voice.calls_for(conversation_id) == []
    assert await console_call(voice, conversation_id) == "daily_limit"


@pytest.mark.parametrize("overrides", [{"voice_call_to": None}])
async def test_without_the_full_setup_nothing_calls(voice: Voice) -> None:
    conversation_id = await voice.silent()
    assert voice.twilio.calls == []
    assert (await voice.webhook(f"{BASE}/api/voice/{conversation_id}/1.x")).status_code == 404


def test_render_gives_the_public_url(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setenv("RENDER_EXTERNAL_URL", BASE)
    values = settings.model_dump(exclude={"public_base_url"})
    assert Settings(**values).public_base_url == BASE
