"""Silence, reminders, closing and the shipment timeline, end to end through the hooks.

Real Postgres and Redis, the fake TMS, a clock the tests move forward, a 60 s reminder delay.
The sweep covers every conversation in the shared test database, so tests check their own
conversations, never the sweep's totals.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import insert, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.agent.templates import TEMPLATES, Template
from app.core.settings import Settings
from app.db.enums import ConversationState, Direction, Language, TimelineEventType
from app.db.models import Conversation, Shipment, TimelineEvent
from app.main import create_app
from app.workers.reminders import RETRY_AFTER
from tests.conftest import ClientFactory
from tests.fake_tms import FakeTms, Fault, FaultyTransport, on_writes
from tests.integration.test_eval_hooks import NOW, Hooks, eval_settings

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
DELAY = 60
REMINDER_EN = TEMPLATES[Template.REMINDER][Language.EN].split("{")[0]


class Clock:
    def __init__(self) -> None:
        self.at = NOW

    def __call__(self) -> Any:
        return self.at

    def wait(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)


class Ops(Hooks):
    def __init__(self, client: httpx.AsyncClient, tms: FakeTms, db_url: str, clock: Clock):
        super().__init__(client, tms, db_url)
        self.clock = clock

    async def sweep(self) -> None:
        response = await self.client.post("/api/admin/reminders/sweep", headers=AUTH)
        assert response.status_code == 200, response.text

    async def state(self, conversation_id: str) -> ConversationState:
        conversation, _ = await self.conversation(conversation_id)
        return conversation.state

    async def timeline(self, awb: str, **params: Any) -> dict[str, Any]:
        response = await self.client.get(
            f"/api/shipments/{awb}/timeline", params=params, headers=AUTH
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def types(self, awb: str) -> list[str]:
        return [event["type"] for event in (await self.timeline(awb, limit=500))["events"]]

    async def reminders_sent(self, conversation_id: str) -> int:
        _, messages = await self.conversation(conversation_id)
        return sum(
            1 for m in messages if m.direction is Direction.OUT and REMINDER_EN in m.masked_text
        )

    async def execute(self, statement: Any) -> None:
        engine = create_async_engine(self._db_url, poolclass=NullPool)
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(statement)
        await engine.dispose()


@pytest.fixture
async def ops(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> AsyncIterator[Ops]:
    clock = Clock()
    tms = FakeTms(0, now=clock)
    configured = eval_settings(settings, committed_url).model_copy(
        update={"admin_token": SecretStr(TOKEN), "reminder_delay_s": DELAY}
    )
    app = create_app(configured, tms_transport=httpx.ASGITransport(app=tms.app), now=clock)
    async with client_for(app) as client:
        yield Ops(client, tms, committed_url, clock)


# Reminders


async def test_a_silent_customer_gets_one_reminder_then_needs_a_human(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)

    ops.clock.wait(DELAY - 1)
    await ops.sweep()
    assert await ops.reminders_sent(conversation_id) == 0  # not yet

    ops.clock.wait(2)
    await ops.sweep()
    await ops.sweep()
    assert await ops.reminders_sent(conversation_id) == 1
    conversation, messages = await ops.conversation(conversation_id)
    assert messages[-1].masked_text.startswith(REMINDER_EN)
    assert conversation.reminder_sent_at is not None
    assert conversation.state is ConversationState.OPENED

    ops.clock.wait(DELAY + 1)  # the second silent window
    await ops.sweep()
    conversation, _ = await ops.conversation(conversation_id)
    assert (conversation.state, conversation.needs_human) == (ConversationState.NO_RESPONSE, True)
    assert conversation.reminder_due_at is None

    ops.clock.wait(10 * DELAY)
    await ops.sweep()
    assert await ops.reminders_sent(conversation_id) == 1
    types = await ops.types(awb)
    assert types.count("reminder_sent") == 1
    assert types[-1] == "closed"


async def test_concurrent_sweeps_send_exactly_one_reminder(ops: Ops) -> None:
    awbs = [ops.ndr("FUTURE_DELIVERY_REQUESTED", "en") for _ in range(3)]
    ids = [(await ops.start(awb))[0] for awb in awbs]
    ops.clock.wait(DELAY + 1)

    responses = await asyncio.gather(*(
        ops.client.post("/api/admin/reminders/sweep", headers=AUTH) for _ in range(12)
    ))  # fmt: skip
    results: list[dict[str, int]] = [response.json() for response in responses]

    assert all(set(r) >= {"reminded", "no_response", "busy", "failed"} for r in results)
    for conversation_id, awb in zip(ids, awbs, strict=True):
        assert await ops.reminders_sent(conversation_id) == 1
        assert (await ops.types(awb)).count("reminder_sent") == 1


async def test_the_database_refuses_a_second_reminder(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    ops.clock.wait(DELAY + 1)
    await ops.sweep()
    shipment_id = (await ops.timeline(awb))["shipment_id"]
    with pytest.raises(IntegrityError):
        await ops.execute(
            insert(TimelineEvent).values(
                shipment_id=shipment_id,
                conversation_id=uuid.UUID(conversation_id),
                type=TimelineEventType.REMINDER_SENT,
                data={},
            )
        )


async def test_a_reply_moves_the_reminder_back(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    ops.clock.wait(DELAY - 10)
    await ops.say(conversation_id, "tomorrow please")
    ops.clock.wait(20)  # past the first due time, not the new one
    await ops.sweep()
    assert await ops.reminders_sent(conversation_id) == 0


async def test_a_customer_who_comes_back_and_goes_quiet_again_gets_no_second_reminder(
    ops: Ops,
) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    ops.clock.wait(DELAY + 1)
    await ops.sweep()
    assert await ops.reminders_sent(conversation_id) == 1
    await ops.say(conversation_id, "tomorrow please")  # back again
    assert await ops.state(conversation_id) is ConversationState.COLLECTING
    ops.clock.wait(DELAY + 1)
    await ops.sweep()
    assert await ops.state(conversation_id) is ConversationState.NO_RESPONSE  # to a person
    assert await ops.reminders_sent(conversation_id) == 1


@pytest.mark.parametrize(
    ("closing", "state"),
    [("STOP", ConversationState.OPTED_OUT), ("you idiot", ConversationState.CLOSED_ABUSE)],
)
async def test_no_reminder_after_opt_out_or_abuse(
    ops: Ops, closing: str, state: ConversationState
) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    await ops.say(conversation_id, closing)
    ops.clock.wait(5 * DELAY)
    await ops.sweep()
    conversation, _ = await ops.conversation(conversation_id)
    assert (conversation.state, conversation.reminder_due_at) == (state, None)
    assert await ops.reminders_sent(conversation_id) == 0


async def test_no_reminder_after_the_outcome_is_written(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    await ops.say(conversation_id, "tomorrow evening")
    await ops.say(conversation_id, "yes")
    ops.clock.wait(5 * DELAY)
    await ops.sweep()
    conversation, _ = await ops.conversation(conversation_id)
    assert conversation.state is ConversationState.RESOLVED


async def test_no_reminder_while_a_person_has_taken_over(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    await ops.execute(
        update(Conversation)
        .where(Conversation.id == uuid.UUID(conversation_id))
        .values(bot_paused=True)
    )
    ops.clock.wait(5 * DELAY)
    await ops.sweep()
    assert await ops.reminders_sent(conversation_id) == 0


async def test_reminders_follow_the_conversation_language(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "ta")
    conversation_id, _ = await ops.start(awb)
    ops.clock.wait(DELAY + 1)
    await ops.sweep()
    _, messages = await ops.conversation(conversation_id)
    expected = TEMPLATES[Template.REMINDER][Language.TA].split("{")[0]
    assert messages[-1].masked_text.startswith(expected)


# The timeline

HAPPY = [
    "ndr_received", "conversation_created",
    "message_out",                                           # opener
    "message_in", "llm_decision", "outcome_proposed",        # "tomorrow evening"
    "message_out",                                           # read-back
    "message_in", "llm_decision", "outcome_confirmed",       # "yes": queued with its row
    "tms_call", "tms_call",                                  # pre-send read, then the write
    "outcome_confirmed", "closed",                           # written; resolved
    "message_out",                                           # "Booked..."
]  # fmt: skip


async def test_the_timeline_holds_every_step_of_a_happy_path(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    await ops.say(conversation_id, "tomorrow evening")
    await ops.say(conversation_id, "yes")
    body = await ops.timeline(awb, limit=500)
    types = [event["type"] for event in body["events"]]
    assert types == HAPPY
    closed = body["events"][-2]
    assert closed["data"] == {"reason": "resolved"}
    # TMS calls are filed by shipment; everything else names the conversation.
    named = {e["conversation_id"] for e in body["events"][1:] if e["type"] != "tms_call"}
    assert named == {conversation_id}
    ids = [event["id"] for event in body["events"]]
    assert ids == sorted(ids)
    # No personal details anywhere in it.
    dumped = json.dumps(body)
    assert "Asha" not in dumped and "98000" not in dumped


async def test_the_timeline_shows_why_a_write_was_skipped(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    await ops.say(conversation_id, "tomorrow evening")
    ops.tms.shipments[awb]["status"] = "RTO_CONFIRMED"  # returned meanwhile
    reply = await ops.say(conversation_id, "yes")
    assert reply == [TEMPLATES[Template.WRITE_SKIPPED][Language.EN]]
    events = (await ops.timeline(awb, limit=500))["events"]
    closed = [e for e in events if e["type"] == "closed"]
    assert closed[-1]["data"]["reason"] == "write_skipped"
    assert [e["type"] for e in events][-1] == "message_out"  # the customer was told
    conversation, _ = await ops.conversation(conversation_id)
    assert conversation.needs_human


async def test_the_timeline_pages(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    conversation_id, _ = await ops.start(awb)
    await ops.say(conversation_id, "tomorrow evening")
    everything = (await ops.timeline(awb, limit=500))["events"]
    seen: list[int] = []
    after = 0
    while True:
        page = await ops.timeline(awb, limit=2, after=after)
        seen += [event["id"] for event in page["events"]]
        if page["next_after"] is None:
            break
        after = page["next_after"]
    assert seen == [event["id"] for event in everything]


# The ops endpoints themselves


async def test_ops_endpoints_need_the_token(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}):
        timeline = await ops.client.get(f"/api/shipments/{awb}/timeline", headers=headers)
        sweep = await ops.client.post("/api/admin/reminders/sweep", headers=headers)
        assert (timeline.status_code, sweep.status_code) == (401, 401)
    unknown = await ops.client.get("/api/shipments/NOPE/timeline", headers=AUTH)
    assert unknown.status_code == 404


async def test_ops_endpoints_are_404_without_a_token_configured(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    app = create_app(eval_settings(settings, committed_url))
    async with client_for(app) as client:
        response = await client.post("/api/admin/reminders/sweep", headers=AUTH)
    assert response.status_code == 404


async def test_a_shipment_id_picks_between_tenants_sharing_an_awb(ops: Ops) -> None:
    awb = ops.ndr("CUSTOMER_NOT_REACHABLE", "en")
    await ops.start(awb)
    shipment_id = (await ops.timeline(awb))["shipment_id"]
    assert (await ops.timeline(awb, shipment_id=shipment_id))["shipment_id"] == shipment_id
    missing = await ops.client.get(
        f"/api/shipments/{awb}/timeline", params={"shipment_id": shipment_id + 10_000},
        headers=AUTH,
    )  # fmt: skip
    assert missing.status_code == 404


async def test_one_conversation_that_fails_does_not_stop_the_others(ops: Ops) -> None:
    broken_awb, fine_awb = (ops.ndr("CUSTOMER_NOT_REACHABLE", "en") for _ in range(2))
    broken, _ = await ops.start(broken_awb)
    fine, _ = await ops.start(fine_awb)
    await ops.execute(  # its stored address can no longer be read
        update(Shipment).where(Shipment.awb == broken_awb).values(address_encrypted="garbage")
    )
    ops.clock.wait(DELAY + 1)
    await ops.sweep()
    assert await ops.reminders_sent(fine) == 1
    conversation, _ = await ops.conversation(broken)
    assert conversation.reminder_sent_at is None
    assert conversation.reminder_due_at == ops.clock.at + RETRY_AFTER  # tried again later


async def test_a_refused_write_still_tells_the_customer(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    # The handoff message went unsent once: the conversation is escalated before it goes out.
    tms = FakeTms(0, now=lambda: NOW)
    app = create_app(
        eval_settings(settings, committed_url),
        tms_transport=FaultyTransport(tms.app, on_writes(*[Fault.REFUSED] * 10)),
        now=lambda: NOW,
    )
    async with client_for(app) as client:
        hooks = Hooks(client, tms, committed_url)
        conversation_id, _ = await hooks.start(hooks.ndr("CUSTOMER_NOT_REACHABLE", "en"))
        await hooks.say(conversation_id, "tomorrow evening")
        reply = await hooks.say(conversation_id, "yes")
        conversation, _ = await hooks.conversation(conversation_id)
    assert reply == [TEMPLATES[Template.WRITE_FAILED][Language.EN]]
    assert (conversation.state, conversation.needs_human) == (ConversationState.ESCALATED, True)
    assert tms.writes == []
