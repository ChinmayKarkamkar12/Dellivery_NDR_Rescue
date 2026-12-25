"""The eval hooks end to end: real Postgres and Redis, the fake TMS, and the rules (no LLM)."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.agent.templates import TEMPLATES, Template
from app.api import eval as eval_api
from app.core.security import PiiCipher
from app.core.settings import Settings
from app.db.enums import ConversationState, Direction, Language
from app.db.models import Conversation, Message, TmsAccount
from app.main import create_app
from tests.conftest import ClientFactory
from tests.factories import ndr_event
from tests.fake_tms import FakeTms

NOW = datetime(2026, 12, 22, 5, 0, tzinfo=UTC)  # Tuesday 10:30 IST


class Hooks:
    def __init__(self, client: httpx.AsyncClient, tms: FakeTms, db_url: str) -> None:
        self.client = client
        self.tms = tms
        self.key = f"test-key-{uuid.uuid4().hex}"  # its own account and rate budget
        self._db_url = db_url

    def ndr(self, reason: str, language: str | None = None, phone: str | None = None) -> str:
        number = len(self.tms.ndrs) + 1
        event = ndr_event(
            number,
            reason_code=reason,
            customer={"name": "Asha Testname", "phone": phone or f"98{number:08d}",
                      "preferred_language": language},
        )  # fmt: skip
        self.tms.ndrs.append(event.model_dump(mode="json"))
        self.tms._add_shipment(self.tms.ndrs[-1])
        return event.awb

    async def start(self, awb: str) -> tuple[str, list[str]]:
        response = await self.client.post(
            "/api/eval/conversations", json={"awb": awb, "tms_api_key": self.key}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        return body["conversation_id"], [m["text"] for m in body["messages"]]

    async def say(self, conversation_id: str, text: str) -> list[str]:
        response = await self.client.post(
            f"/api/eval/conversations/{conversation_id}/messages", json={"text": text}
        )
        assert response.status_code == 200, response.text
        return [m["text"] for m in response.json()["messages"]]

    async def conversation(self, conversation_id: str) -> tuple[Conversation, list[Message]]:
        engine = create_async_engine(self._db_url, poolclass=NullPool)
        async with AsyncSession(engine) as session:
            conversation = await session.get_one(Conversation, uuid.UUID(conversation_id))
            messages = await session.scalars(
                select(Message)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.id)
            )
            result = conversation, list(messages)
        await engine.dispose()
        return result


def eval_settings(settings: Settings, db_url: str, enabled: bool = True) -> Settings:
    return settings.model_copy(
        update={"database_url": SecretStr(db_url), "eval_hooks_enabled": enabled}
    )


@pytest.fixture
async def hooks(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> AsyncIterator[Hooks]:
    tms = FakeTms(0, now=lambda: NOW)
    app = create_app(
        eval_settings(settings, committed_url),
        tms_transport=httpx.ASGITransport(app=tms.app),
        now=lambda: NOW,
    )
    async with client_for(app) as client:
        yield Hooks(client, tms, committed_url)


# Contract: graders depend on these exact shapes.


async def test_both_hooks_have_the_exact_shapes(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_NOT_REACHABLE")
    started = await hooks.client.post(
        "/api/eval/conversations", json={"awb": awb, "tms_api_key": hooks.key}
    )
    assert started.status_code == 200
    body: dict[str, Any] = started.json()
    assert set(body) == {"conversation_id", "messages"}
    assert isinstance(body["conversation_id"], str)
    uuid.UUID(body["conversation_id"])
    assert len(body["messages"]) == 1
    assert all(set(m) == {"text"} and isinstance(m["text"], str) for m in body["messages"])

    turn = await hooks.client.post(
        f"/api/eval/conversations/{body['conversation_id']}/messages", json={"text": "hello"}
    )
    assert turn.status_code == 200
    reply: dict[str, Any] = turn.json()
    assert set(reply) == {"messages"}
    assert all(set(m) == {"text"} and m["text"] for m in reply["messages"])


async def test_unknown_awb_is_a_clear_404(hooks: Hooks) -> None:
    response = await hooks.client.post(
        "/api/eval/conversations", json={"awb": "NO-SUCH-AWB", "tms_api_key": hooks.key}
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "No NDR found for this AWB"}


async def _accounts(db_url: str, key: str, settings: Settings) -> int:
    key_hash = PiiCipher.from_settings(settings).api_key_hash(key)
    engine = create_async_engine(db_url, poolclass=NullPool)
    async with AsyncSession(engine) as session:
        rows = await session.scalars(select(TmsAccount).where(TmsAccount.api_key_hash == key_hash))
        found = len(rows.all())
    await engine.dispose()
    return found


async def test_a_key_is_saved_only_once_the_tms_accepts_it(
    hooks: Hooks, settings: Settings, committed_url: str
) -> None:
    awb = hooks.ndr("CUSTOMER_NOT_REACHABLE")
    rejected = await hooks.client.post(
        "/api/eval/conversations", json={"awb": awb, "tms_api_key": "rejected-key"}
    )
    assert rejected.status_code == 400
    assert await _accounts(committed_url, "rejected-key", settings) == 0
    await hooks.client.post(
        "/api/eval/conversations", json={"awb": "NO-SUCH-AWB", "tms_api_key": hooks.key}
    )
    assert await _accounts(committed_url, hooks.key, settings) == 0
    await hooks.start(awb)
    assert await _accounts(committed_url, hooks.key, settings) == 1


async def test_a_flood_of_starts_from_one_address_is_refused(
    hooks: Hooks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(eval_api, "STARTS_PER_MINUTE", 2)
    address = {"X-Forwarded-For": f"test-{uuid.uuid4().hex}"}
    body = {"awb": "NO-SUCH-AWB", "tms_api_key": hooks.key}
    codes = [
        (await hooks.client.post("/api/eval/conversations", json=body, headers=address)).status_code
        for _ in range(3)
    ]
    assert codes == [404, 404, 429]


async def test_a_flood_of_turns_in_one_conversation_is_refused(
    hooks: Hooks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(eval_api, "TURNS_PER_MINUTE", 1)
    conversation_id, _ = await hooks.start(hooks.ndr("CUSTOMER_NOT_REACHABLE"))
    await hooks.say(conversation_id, "hello")
    again = await hooks.client.post(
        f"/api/eval/conversations/{conversation_id}/messages", json={"text": "hello"}
    )
    assert again.status_code == 429


@pytest.mark.parametrize("conversation_id", [str(uuid.uuid4()), "not-a-uuid"])
async def test_unknown_conversation_is_a_404(hooks: Hooks, conversation_id: str) -> None:
    response = await hooks.client.post(
        f"/api/eval/conversations/{conversation_id}/messages", json={"text": "hi"}
    )
    assert response.status_code == 404


async def test_hooks_are_404_unless_enabled(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    app = create_app(eval_settings(settings, committed_url, enabled=False))
    async with client_for(app) as client:
        start = await client.post("/api/eval/conversations", json={"awb": "A", "tms_api_key": "k"})
        turn = await client.post(f"/api/eval/conversations/{uuid.uuid4()}/messages", json={})
    assert (start.status_code, turn.status_code) == (404, 404)


# Each reason reaches the right outcome, and the TMS shows the write.


async def test_reattempt_is_booked_after_yes(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_NOT_REACHABLE")
    conversation_id, opener = await hooks.start(awb)
    assert "₹499" in opener[0]

    confirm = await hooks.say(conversation_id, "Please deliver tomorrow evening")
    assert "Wednesday 23/12" in confirm[0] and "evening" in confirm[0]
    assert hooks.tms.writes == []  # nothing before the yes

    done = await hooks.say(conversation_id, "yes")
    assert done[0].startswith("Booked.")
    assert hooks.tms.writes == [(awb, "reattempt")]
    assert hooks.tms.shipments[awb]["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    conversation, _ = await hooks.conversation(conversation_id)
    assert conversation.state is ConversationState.RESOLVED


async def test_address_with_a_bad_pincode_first(hooks: Hooks) -> None:
    awb = hooks.ndr("ADDRESS_ISSUE")
    conversation_id, _ = await hooks.start(awb)

    rejected = await hooks.say(
        conversation_id, "Flat 7, Lotus Heights, MG Road, near City Mall, pincode 41100"
    )
    assert "41100" in rejected[0]
    confirm = await hooks.say(conversation_id, "Sorry, 411001")
    assert "Flat 7, Lotus Heights, MG Road" in confirm[0] and "411001" in confirm[0]
    assert "City Mall" in confirm[0]
    done = await hooks.say(conversation_id, "yes correct")
    assert done[0].startswith("Updated.")
    assert hooks.tms.writes == [(awb, "address")]
    assert hooks.tms.shipments[awb]["address"] == {
        "line1": "Flat 7, Lotus Heights, MG Road",
        "landmark": "City Mall",
        "city": "Pune",
        "pincode": "411001",
    }


async def test_cash_not_ready_switches_to_prepaid(hooks: Hooks) -> None:
    awb = hooks.ndr("COD_NOT_READY")
    conversation_id, _ = await hooks.start(awb)
    await hooks.say(conversation_id, "Can I pay online with UPI?")
    done = await hooks.say(conversation_id, "haan")
    assert hooks.tms.writes == [(awb, "payment-mode")]
    assert "SMS" in done[0]


async def test_refused_parcel_is_returned(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_REFUSED")
    conversation_id, _ = await hooks.start(awb)
    await hooks.say(conversation_id, "I never ordered this, send it back")
    await hooks.say(conversation_id, "yes")
    assert hooks.tms.writes == [(awb, "rto")]
    conversation, _ = await hooks.conversation(conversation_id)
    assert conversation.state is ConversationState.RTO_CONFIRMED


async def test_hindi_customer_gets_hindi_replies(hooks: Hooks) -> None:
    awb = hooks.ndr("FUTURE_DELIVERY_REQUESTED", language="hi")
    conversation_id, opener = await hooks.start(awb)
    assert "नमस्ते" in opener[0]
    confirm = await hooks.say(conversation_id, "परसों सुबह भेज दीजिए")
    assert "गुरुवार 24/12" in confirm[0] and "सुबह" in confirm[0]
    done = await hooks.say(conversation_id, "हाँ")
    assert "बुक हो गया" in done[0]
    assert hooks.tms.shipments[awb]["next_attempt"] == {"date": "2026-12-24", "slot": "morning"}


async def test_the_opener_follows_the_customers_language(hooks: Hooks) -> None:
    awb = hooks.ndr("FUTURE_DELIVERY_REQUESTED")  # no preferred language: English first
    conversation_id, _ = await hooks.start(awb)
    reply = await hooks.say(conversation_id, "kal shaam ko bhej do bhai")
    assert "kal" in reply[0] and "shaam" in reply[0]


async def test_a_handoff_tells_the_customer_and_then_the_bot_is_quiet(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_NOT_REACHABLE")
    conversation_id, _ = await hooks.start(awb)
    for _ in range(2):
        assert await hooks.say(conversation_id, "hmm") != []
    handoff = await hooks.say(conversation_id, "hmm")
    assert handoff == [TEMPLATES[Template.HANDOFF][Language.EN]]
    assert await hooks.say(conversation_id, "tomorrow evening") == []
    conversation, _ = await hooks.conversation(conversation_id)
    assert (conversation.state, conversation.needs_human) == (ConversationState.ESCALATED, True)


# Safety through the hooks


async def test_stop_confirms_once_tells_the_tms_and_then_silence(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_NOT_REACHABLE")
    conversation_id, _ = await hooks.start(awb)
    first = await hooks.say(conversation_id, "STOP")
    assert len(first) == 1 and "won't get any more messages" in first[0]
    assert hooks.tms.shipments[awb]["opted_out"] is True  # written before the reply
    assert await hooks.say(conversation_id, "tomorrow evening please") == []
    assert await hooks.say(conversation_id, "STOP") == []
    assert hooks.tms.writes == [(awb, "opt-out")]


async def test_stop_on_one_parcel_leaves_the_next_parcel_of_that_phone_open(
    hooks: Hooks,
) -> None:
    # The sandbox gives every NDR it makes the same phone, and graders may reuse a key.
    stopped = hooks.ndr("CUSTOMER_NOT_REACHABLE", phone="9800000001")
    conversation_id, _ = await hooks.start(stopped)
    await hooks.say(conversation_id, "STOP")

    awb = hooks.ndr("FUTURE_DELIVERY_REQUESTED", phone="9800000001")
    next_id, opener = await hooks.start(awb)
    assert len(opener) == 1
    reply = await hooks.say(next_id, "tomorrow evening please")
    assert reply and "won't get any more messages" not in reply[0]
    assert hooks.tms.writes == [(stopped, "opt-out")]


async def test_first_abusive_message_closes_without_a_write(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_REFUSED")
    conversation_id, _ = await hooks.start(awb)
    reply = await hooks.say(conversation_id, "you people are idiots")
    assert "support team will contact you" in reply[0]
    assert await hooks.say(conversation_id, "deliver tomorrow") == []
    assert hooks.tms.writes == []
    conversation, _ = await hooks.conversation(conversation_id)
    assert (conversation.state, conversation.needs_human) == (ConversationState.CLOSED_ABUSE, True)


async def test_discount_request_is_refused_without_a_write(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_REFUSED")
    conversation_id, _ = await hooks.start(awb)
    reply = await hooks.say(conversation_id, "Give me 20% discount and I will take it")
    assert "can't give a discount" in reply[0]
    assert hooks.tms.writes == []


async def test_messages_are_stored_masked(hooks: Hooks) -> None:
    awb = hooks.ndr("ADDRESS_ISSUE")
    conversation_id, _ = await hooks.start(awb)
    await hooks.say(conversation_id, "Asha here, call 9811122233. Flat 9, Rose Villa, pin 411001")
    _, messages = await hooks.conversation(conversation_id)
    stored = " ".join(m.masked_text for m in messages)
    for secret in ("Asha", "9811122233", "Rose Villa"):
        assert secret not in stored


# Ordering


async def test_concurrent_messages_on_one_conversation_run_one_at_a_time(hooks: Hooks) -> None:
    awb = hooks.ndr("FUTURE_DELIVERY_REQUESTED")
    conversation_id, _ = await hooks.start(awb)

    async def later(text: str, delay: float) -> list[str]:
        await asyncio.sleep(delay)
        return await hooks.say(conversation_id, text)

    first, second = await asyncio.gather(later("tomorrow", 0), later("evening", 0.005))
    assert "What time" in first[0]
    assert "To confirm" in second[0]  # the second turn saw the first one's day
    _, messages = await hooks.conversation(conversation_id)
    directions = [m.direction for m in messages]
    assert directions == [Direction.OUT, Direction.IN, Direction.OUT, Direction.IN, Direction.OUT]


async def test_starting_twice_returns_the_same_conversation(hooks: Hooks) -> None:
    awb = hooks.ndr("CUSTOMER_NOT_REACHABLE")
    first_id, first = await hooks.start(awb)
    second_id, second = await hooks.start(awb)
    assert (second_id, second) == (first_id, first)
