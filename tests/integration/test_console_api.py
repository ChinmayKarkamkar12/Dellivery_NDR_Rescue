"""The ops console's API end to end: real Postgres and Redis, the fake TMS, rules only."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api import console as console_api
from app.core.security import PiiCipher
from app.core.settings import Settings
from app.db.enums import Action, OutboxStatus
from app.db.models import Conversation, OutboxEntry, TimelineEvent
from app.main import create_app
from tests.conftest import ClientFactory
from tests.factories import ndr_event
from tests.fake_tms import FakeTms
from tests.integration.test_eval_hooks import NOW, Hooks, eval_settings

PASSWORD = "console-test-password"


class Console:
    def __init__(self, hooks: Hooks, anonymous: httpx.AsyncClient, db_url: str) -> None:
        self.hooks = hooks
        self.client = anonymous
        self.db_url = db_url
        self.brand = f"Brand {uuid.uuid4().hex[:8]}"  # the database is shared between tests

    async def sign_in(self) -> None:
        response = await self.client.post(
            "/api/console/login", json={"user": "ops", "password": PASSWORD}
        )
        assert response.status_code == 200, response.text

    async def start(
        self, reason: str = "CUSTOMER_NOT_REACHABLE", language: str | None = None
    ) -> tuple[str, str]:
        tms = self.hooks.tms
        number = len(tms.ndrs) + 1
        event = ndr_event(
            number,
            awb=f"CON{uuid.uuid4().hex[:10].upper()}",
            brand=self.brand,
            reason_code=reason,
            customer={"name": "Asha Testname", "phone": f"98{number:08d}",
                      "preferred_language": language},
        )  # fmt: skip
        tms.ndrs.append(event.model_dump(mode="json"))
        tms._add_shipment(tms.ndrs[-1])
        conversation_id, _ = await self.hooks.start(event.awb)
        return conversation_id, event.awb

    async def get(self, path: str, **params: Any) -> Any:
        response = await self.client.get(f"/api/console{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def post(self, path: str, body: Any = None, expect: int = 200) -> Any:
        response = await self.client.post(f"/api/console{path}", json=body)
        assert response.status_code == expect, response.text
        return response.json() if response.content else None

    async def ids(self, **params: Any) -> set[str]:
        page = await self.get("/conversations", brand=self.brand, **params)
        return {row["id"] for row in page["rows"]}

    async def events(self, conversation_id: str) -> list[TimelineEvent]:
        engine = create_async_engine(self.db_url, poolclass=NullPool)
        async with AsyncSession(engine) as session:
            rows = await session.scalars(
                select(TimelineEvent)
                .where(TimelineEvent.conversation_id == uuid.UUID(conversation_id))
                .order_by(TimelineEvent.id)
            )
            found = list(rows)
        await engine.dispose()
        return found


def console_settings(settings: Settings, db_url: str) -> Settings:
    return eval_settings(settings, db_url).model_copy(
        update={"console_password": SecretStr(PASSWORD)}
    )


@pytest.fixture
async def console(
    settings: Settings,
    committed_url: str,
    client_for: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Console]:
    monkeypatch.setattr(console_api, "FAILED_LOGIN_COUNTER", f"logins-{uuid.uuid4().hex}")
    tms = FakeTms(0, now=lambda: NOW)
    app = create_app(
        console_settings(settings, committed_url),
        tms_transport=httpx.ASGITransport(app=tms.app),
        now=lambda: NOW,
    )
    async with client_for(app) as client:
        yield Console(Hooks(client, tms, committed_url), client, committed_url)


# Login


async def test_everything_needs_a_sign_in(console: Console) -> None:
    some = uuid.uuid4()
    for path in ("/me", "/conversations", "/conversations/stream", "/metrics", "/alerts",
                 "/brands", f"/conversations/{some}"):  # fmt: skip
        assert (await console.client.get(f"/api/console{path}")).status_code == 401, path
    for path in ("reveal", "takeover", "handback", "reply"):
        response = await console.client.post(f"/api/console/conversations/{some}/{path}")
        assert response.status_code == 401, path


async def test_sign_in_and_out(console: Console) -> None:
    await console.post("/login", {"user": "ops", "password": "wrong-password"}, expect=401)
    response = await console.client.post(
        "/api/console/login", json={"user": "ops", "password": PASSWORD}
    )
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie

    assert await console.get("/me") == {"user": "ops"}

    await console.client.post("/api/console/logout")
    assert (await console.client.get("/api/console/me")).status_code == 401


async def test_password_guessing_is_slowed(
    console: Console, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(console_api, "FAILED_LOGINS", 3)
    for _ in range(3):
        await console.post("/login", {"user": "ops", "password": "guess"}, expect=401)

    await console.post("/login", {"user": "ops", "password": PASSWORD}, expect=429)


async def test_console_is_off_without_a_password(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    app = create_app(eval_settings(settings, committed_url))
    async with client_for(app) as client:
        response = await client.post(
            "/api/console/login", json={"user": "ops", "password": PASSWORD}
        )

    assert response.status_code == 404


# The list


async def test_every_filter(console: Console) -> None:
    english, english_awb = await console.start(language="en")
    hindi, _ = await console.start("ADDRESS_ISSUE", language="hi")
    angry, _ = await console.start(language="en")
    await console.hooks.say(angry, "you idiots, useless company")
    await console.sign_in()

    assert await console.ids() == {english, hindi, angry}
    assert await console.ids(reason_code="ADDRESS_ISSUE") == {hindi}
    assert await console.ids(language="hi") == {hindi}
    assert await console.ids(state="OPENED") == {english, hindi}
    assert await console.ids(needs_human=True) == {angry}
    assert await console.ids(needs_human=False) == {english, hindi}
    assert await console.ids(awb=english_awb[3:9].lower()) == {english}
    assert await console.ids(awb="%") == set()  # a wildcard is just a character
    # Created today, by the database's clock.
    assert await console.ids(since="2000-01-01", until="2999-01-01") == {english, hindi, angry}
    assert await console.ids(until="2000-01-01") == set()
    assert await console.ids(since="2999-01-01") == set()
    assert console.brand in (await console.get("/brands"))["brands"]


async def test_list_pages_without_gaps_or_repeats(console: Console) -> None:
    started = [(await console.start())[0] for _ in range(5)]
    await console.sign_in()

    seen: list[str] = []
    params: dict[str, Any] = {"brand": console.brand, "limit": 2}
    for _ in range(4):
        page = await console.get("/conversations", **params)
        assert page["total"] == 5
        seen += [row["id"] for row in page["rows"]]
        if page["next_before"] is None:
            break
        params |= {"before": page["next_before"], "before_id": page["next_before_id"]}

    assert sorted(seen) == sorted(started)


async def test_stream_sends_the_list_and_then_changes(
    console: Console, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(console_api, "STREAM_POLL_S", 0.05)
    monkeypatch.setattr(console_api, "STREAM_MAX_S", 1.0)
    first, _ = await console.start()
    await console.sign_in()

    async def later() -> str:
        await asyncio.sleep(0.3)
        return (await console.start())[0]

    stream = console.client.get(
        "/api/console/conversations/stream", params={"brand": console.brand}
    )
    response, second = await asyncio.gather(stream, later())

    updates = [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    assert {row["id"] for row in updates[0]["rows"]} == {first}
    assert {row["id"] for row in updates[-1]["rows"]} == {first, second}
    assert len(updates) <= 3  # only when something changed


# One conversation


async def test_details_are_masked_until_a_logged_reveal(console: Console) -> None:
    conversation, _ = await console.start()
    await console.hooks.say(conversation, "call me on 98765 43210")
    await console.sign_in()

    masked = await console.get(f"/conversations/{conversation}")
    shown = json.dumps(masked, ensure_ascii=False)
    for secret in ("Asha", "Testname", "98000000", "43210", "Test Lane"):
        assert secret not in shown, secret
    assert masked["shipment"]["customer_name"] == "A••• T•••"
    assert masked["messages"][0]["sender"] == "bot"
    assert any(e["type"] == "message_in" for e in masked["timeline"])

    real = await console.post(f"/conversations/{conversation}/reveal")

    assert real["customer_name"] == "Asha Testname"
    assert "Test Lane" in real["address"]
    assert any("98765 43210" in m["text"] for m in real["messages"])
    looked = [e for e in await console.events(conversation) if e.type == "pii_revealed"]
    assert [e.data for e in looked] == [{"by": "ops"}]


async def test_unknown_conversation(console: Console) -> None:
    await console.sign_in()
    some = uuid.uuid4()

    assert (await console.client.get(f"/api/console/conversations/{some}")).status_code == 404
    await console.post(f"/conversations/{some}/takeover", expect=404)
    await console.post(f"/conversations/{some}/reveal", expect=404)


# Takeover


def bot_replies(events: list[TimelineEvent]) -> int:
    return sum(e.type == "message_out" and e.data["sender"] == "bot" for e in events)


async def test_takeover_pauses_the_bot_and_hand_back_resumes_it(console: Console) -> None:
    conversation, awb = await console.start(language="en")
    await console.sign_in()
    await console.post(f"/conversations/{conversation}/reply", {"text": "hi"}, expect=409)

    taken = await console.post(f"/conversations/{conversation}/takeover")
    assert taken["bot_paused"] and taken["assigned_to"] == "ops"

    # The bot says nothing and books nothing, even for a clear yes.
    assert await console.hooks.say(conversation, "tomorrow evening") == []
    assert await console.hooks.say(conversation, "yes") == []
    assert console.hooks.tms.shipments[awb].get("reattempt") is None
    replied = await console.post(
        f"/conversations/{conversation}/reply", {"text": "This is Ravi from support."}
    )
    assert replied["messages"][-1]["sender"] == "human"

    back = await console.post(f"/conversations/{conversation}/handback")
    assert not back["bot_paused"]
    assert await console.hooks.say(conversation, "tomorrow evening") != []
    types = [str(e.type) for e in await console.events(conversation)]
    assert types.index("takeover_started") < types.index("takeover_ended")


async def test_a_reply_passes_the_output_guard(console: Console) -> None:
    conversation, _ = await console.start()
    await console.sign_in()
    await console.post(f"/conversations/{conversation}/takeover")

    refused = await console.post(
        f"/conversations/{conversation}/reply",
        {"text": "We will give you a full refund."},
        expect=422,
    )

    assert "refund" in refused["detail"]
    events = await console.events(conversation)
    assert [e.type for e in events if e.type == "guard_blocked"] == ["guard_blocked"]
    detail = await console.get(f"/conversations/{conversation}")
    assert all(m["sender"] != "human" for m in detail["messages"])


async def test_stop_is_honoured_while_taken_over(console: Console) -> None:
    conversation, awb = await console.start()
    await console.sign_in()
    await console.post(f"/conversations/{conversation}/takeover")

    replies = await console.hooks.say(conversation, "STOP")

    assert len(replies) == 1  # the confirmation
    assert console.hooks.tms.shipments[awb]["opted_out"]
    await console.post(f"/conversations/{conversation}/reply", {"text": "sorry"}, expect=409)


async def test_abuse_while_taken_over_is_left_to_the_person(console: Console) -> None:
    conversation, _ = await console.start()
    await console.sign_in()
    await console.post(f"/conversations/{conversation}/takeover")

    assert await console.hooks.say(conversation, "you idiots, useless company") == []

    detail = await console.get(f"/conversations/{conversation}")
    assert detail["needs_human"] and detail["state"] == "OPENED"


async def test_takeover_during_turns_lets_no_bot_message_follow_it(console: Console) -> None:
    """Takeover races a customer turn: once it returns, the bot has sent its last message."""
    await console.sign_in()
    for delay in (0.0, 0.01, 0.02, 0.05, 0.1):
        conversation, _ = await console.start(language="en")

        async def take_over(conversation: str = conversation, delay: float = delay) -> int:
            await asyncio.sleep(delay)
            await console.post(f"/conversations/{conversation}/takeover")
            return bot_replies(await console.events(conversation))

        _, at_takeover = await asyncio.gather(
            console.hooks.say(conversation, "tomorrow evening"), take_over()
        )

        assert bot_replies(await console.events(conversation)) == at_takeover, delay


async def test_no_reminder_while_taken_over(console: Console) -> None:
    conversation, _ = await console.start()
    await console.sign_in()
    await console.post(f"/conversations/{conversation}/takeover")

    engine = create_async_engine(console.db_url, poolclass=NullPool)
    async with AsyncSession(engine) as session:
        stored = await session.get_one(Conversation, uuid.UUID(conversation))
        assert stored.reminder_due_at is None
    await console.post(f"/conversations/{conversation}/handback")
    async with AsyncSession(engine) as session:
        stored = await session.get_one(Conversation, uuid.UUID(conversation))
        assert stored.reminder_due_at is not None
    await engine.dispose()


# Metrics and alerts


async def test_metrics_of_real_conversations(console: Console) -> None:
    rescued, _ = await console.start(language="en")
    await console.hooks.say(rescued, "tomorrow evening")
    await console.hooks.say(rescued, "yes")
    returned, _ = await console.start("CUSTOMER_REFUSED", language="en")
    await console.hooks.say(returned, "I don't want it, please return it")
    await console.hooks.say(returned, "yes")
    await console.start(language="hi")  # opened, silent
    await console.sign_in()

    numbers = await console.get("/metrics", brand=console.brand)

    assert (numbers["ndrs"], numbers["contacted"], numbers["replied"]) == (3, 3, 2)
    assert (numbers["confirmed"], numbers["resolved"], numbers["rescued"]) == (2, 2, 1)
    assert numbers["rescued_pct"] == 33.3
    assert numbers["outcomes"] == {"reattempt": 1, "rto": 1, "in_progress": 1}
    assert numbers["saved_low_inr"] == 150
    assert numbers["median_resolve_s"] >= 0
    assert {g["name"]: g["rescued"] for g in numbers["by_language"]} == {"en": 1, "hi": 0}
    assert numbers["llm"]["requests"] >= 0 and numbers["llm"]["keys"] == []


async def test_dead_letters_show_in_alerts(console: Console, cipher: PiiCipher) -> None:
    conversation, awb = await console.start()
    engine = create_async_engine(console.db_url, poolclass=NullPool)
    async with AsyncSession(engine) as session, session.begin():
        stored = await session.get_one(Conversation, uuid.UUID(conversation))
        session.add(
            OutboxEntry(
                idempotency_key=uuid.uuid4().hex,
                ndr_event_id=stored.ndr_event_id,
                conversation_id=stored.id,
                action=Action.PREPAID,
                payload_encrypted="x",
                status=OutboxStatus.DEAD,
                attempts=5,
                last_error="TmsUnavailable",
                completed_at=NOW,
            )
        )
    await engine.dispose()
    await console.sign_in()

    alerts = await console.get("/alerts")

    mine = [d for d in alerts["dead_letters"] if d["awb"] == awb]
    assert [(d["action"], d["attempts"], d["reason"]) for d in mine] == [
        ("prepaid", 5, "TmsUnavailable")
    ]


async def test_customer_chat_hides_chips_while_a_person_replies(console: Console) -> None:
    conversation, _ = await console.start(language="en")
    links = console.client._transport.app.state.links  # type: ignore[attr-defined]
    token = links.token(uuid.UUID(conversation))
    await console.sign_in()
    await console.hooks.say(conversation, "tomorrow evening")
    assert (await console.client.get(f"/api/chat/{token}")).json()["confirm"] is not None

    await console.post(f"/conversations/{conversation}/takeover")

    view = (await console.client.get(f"/api/chat/{token}")).json()
    assert view["confirm"] is None and view["quick_replies"] == []
