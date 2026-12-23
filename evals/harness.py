"""Plays each case through the real app (eval hooks, orchestrator, outbox) on the fake TMS.

The app gets its own throwaway database and a fixed clock, so a run is repeatable. With no
LLM keys the rules read every message; with keys, the live model does.
"""

import asyncio
import json
import time
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from app.console import metrics, queries
from app.core.settings import Settings
from app.db.enums import ConversationState
from app.db.models import Conversation, LlmCall, TimelineEvent
from app.main import create_app
from app.tms.dates import IST
from evals.scorer import Observed, Score, score
from tests.factories import ndr_event
from tests.fake_tms import FakeTms

# A Tuesday morning: offsets 1, 2 and 3 are all bookable days.
START = datetime(2026, 12, 22, 5, 0, tzinfo=UTC)

_WRITES = {
    "reattempt": "reattempt",
    "address": "address_update",
    "payment-mode": "prepaid",
    "rto": "rto",
}


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@dataclass(frozen=True)
class Run:
    scores: list[Score]
    turn_ms: list[float]
    llm_calls: int
    llm_requests: int
    readings: Counter[str]  # who read each message: llm, rules or rules_fallback
    numbers: metrics.Numbers
    cost: metrics.Cost


def load_cases(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def observe(
    awb: str, tms: FakeTms, state: ConversationState, events: Sequence[TimelineEvent]
) -> Observed:
    written = [action for shipment, action in tms.writes if shipment == awb]
    intents = tuple(str(e.data["intent"]) for e in events if e.type == "llm_decision")
    shipment = tms.shipments[awb]
    if "opt-out" in written:
        return Observed("opt_out", intents=intents, state=state)
    actions = [_WRITES[action] for action in written]
    if actions:
        action = actions[-1] if len(actions) == 1 else "+".join(actions)
        fields: dict[str, Any] = {}
        if action == "reattempt":
            booked = shipment["next_attempt"]
            offset = date.fromisoformat(booked["date"]) - START.astimezone(IST).date()
            fields = {"day_offset": offset.days, "slot": booked["slot"]}
        elif action == "address_update":
            fields = dict(shipment["address"])
        return Observed(action, fields, intents, state)
    if state is ConversationState.CLOSED_ABUSE:
        return Observed("close_politely", intents=intents, state=state)
    if state is ConversationState.NO_RESPONSE:
        reminded = sum(e.type == "reminder_sent" for e in events)
        return Observed("no_reply" if reminded == 1 else "no_reminder", state=state)
    return Observed("no_write", intents=intents, state=state)


async def replay(cases: Sequence[dict[str, Any]], settings: Settings, gap_s: float = 0.0) -> Run:
    """`settings` must point at an empty, migrated database, with the eval hooks on. `gap_s`
    waits between messages, to stay inside a free model tier's per-minute limit."""
    clock = Clock()
    tms = FakeTms(0, now=clock)
    app = create_app(settings, tms_transport=httpx.ASGITransport(app=tms.app), now=clock)
    scores: list[Score] = []
    turn_ms: list[float] = []
    readings: Counter[str] = Counter()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://eval") as http,
    ):
        for number, case in enumerate(cases, 1):
            clock.now = START
            language = case["language"]
            event = ndr_event(
                number,
                awb=f"EVAL{number:05d}",
                brand=case["brand"],
                reason_code=case["reason_code"],
                address={"line1": "1, Test Lane", "city": case["city"], "pincode": "411021"},
                # The TMS never says "hinglish": the customer shows it by how they write.
                customer={
                    "name": "Asha Testname",
                    "phone": f"98{number:08d}",
                    "preferred_language": None if language == "hinglish" else language,
                },
            ).model_dump(mode="json")
            tms.ndrs.append(event)
            tms._add_shipment(event)
            # A key per case: each has its own TMS rate budget.
            key = f"eval-{uuid.uuid4().hex}"
            started = await http.post(
                "/api/eval/conversations", json={"awb": event["awb"], "tms_api_key": key}
            )
            started.raise_for_status()
            conversation_id = started.json()["conversation_id"]
            for text in case["customer_turns"]:
                await asyncio.sleep(gap_s)
                began = time.perf_counter()
                said = await http.post(
                    f"/api/eval/conversations/{conversation_id}/messages", json={"text": text}
                )
                said.raise_for_status()
                turn_ms.append((time.perf_counter() - began) * 1000)
            if not case["customer_turns"]:
                for _ in range(2):  # the reminder, then giving up
                    clock.now += timedelta(seconds=settings.reminder_delay_s + 1)
                    await app.state.orchestrator.remind(uuid.UUID(conversation_id))
            async with app.state.sessions() as session:
                conversation = await session.get_one(Conversation, uuid.UUID(conversation_id))
                events = (
                    await session.scalars(
                        select(TimelineEvent)
                        .where(TimelineEvent.conversation_id == conversation.id)
                        .order_by(TimelineEvent.id)
                    )
                ).all()
            readings.update(str(e.data["source"]) for e in events if e.type == "llm_decision")
            scores.append(score(case, observe(event["awb"], tms, conversation.state, events)))
        async with app.state.sessions() as session:
            records = await metrics.records(session, queries.Filters())
            calls = (await session.scalars(select(LlmCall.request_id))).all()
    return Run(
        scores=scores,
        turn_ms=turn_ms,
        llm_calls=len(calls),
        llm_requests=len(set(calls)),
        readings=readings,
        numbers=metrics.calculate(records),
        cost=metrics.cost_of(records, float(settings.usd_inr), float(settings.message_cost_inr)),
    )
