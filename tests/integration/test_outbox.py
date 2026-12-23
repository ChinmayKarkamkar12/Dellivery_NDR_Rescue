"""The outbox under faults: lost responses, refusals and a sender that died mid-write."""

import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import date

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.security import PiiCipher
from app.db.enums import ConversationState, OutboxStatus, TimelineEventType
from app.db.models import Conversation, OutboxEntry, Shipment, TimelineEvent
from app.db.repositories import NdrRepository, OutboxRepository, TmsAccountRepository
from app.tms.client import create_http_client
from app.tms.commands import Command, Reattempt, ReturnToOrigin, Slot, idempotency_key
from app.tms.limiter import Priority, RateLimiter
from app.tms.registry import TmsClients
from app.workers.outbox import OutboxConfig, OutboxProcessor
from tests.factories import ndr_event
from tests.fake_tms import FakeTms, Fault, FaultyTransport, on_writes
from tests.integration.test_eval_hooks import NOW

TOMORROW = date(2026, 12, 23)


@dataclass
class Setup:
    sessions: async_sessionmaker[AsyncSession]
    tms: FakeTms
    transport: FaultyTransport
    processor: OutboxProcessor


@pytest.fixture
async def make(
    committed_url: str, redis: Redis, cipher: PiiCipher
) -> AsyncIterator[Callable[..., Setup]]:
    engine = create_async_engine(committed_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    clients: list[httpx.AsyncClient] = []

    def build(*faults: Fault, dedupe: bool = True) -> Setup:
        """`faults` hit the TMS writes in order; reads always work."""
        tms = FakeTms(0, now=lambda: NOW, dedupe=dedupe)
        transport = FaultyTransport(tms.app, on_writes(*faults))
        http = create_http_client("http://tms", transport)
        clients.append(http)
        registry = TmsClients(http, redis, cipher, sessions, now=lambda: NOW)
        processor = OutboxProcessor(
            sessions, cipher, registry, OutboxConfig(retry_base_s=0, lease_s=60)
        )
        return Setup(sessions, tms, transport, processor)

    yield build
    for http in clients:
        await http.aclose()
    await engine.dispose()


async def queue(setup: Setup, cipher: PiiCipher, command: Command) -> uuid.UUID:
    """A conversation waiting on one write, as after the customer's yes."""
    number = len(setup.tms.ndrs) + 1
    event = ndr_event(number, awb=f"OBX{uuid.uuid4().hex[:10]}")
    setup.tms.ndrs.append(event.model_dump(mode="json"))
    setup.tms._add_shipment(setup.tms.ndrs[-1])
    async with setup.sessions.begin() as session:
        account = await TmsAccountRepository(session, cipher).get_or_create(
            f"key-{uuid.uuid4().hex}", "Test"
        )
        await NdrRepository(session, cipher).ingest(account, [event])
        conversation = (
            await session.scalars(
                select(Conversation)
                .join(Shipment, Shipment.id == Conversation.shipment_id)
                .where(Shipment.awb == event.awb)
            )
        ).one()
        conversation.state = ConversationState.WRITING_BACK
        await OutboxRepository(session, cipher).enqueue(
            idempotency_key=idempotency_key(account, event.awb, 1, command),
            ndr_event_id=conversation.ndr_event_id,
            conversation_id=conversation.id,
            action=command.action,
            payload=command.body(),
        )
        return conversation.id


async def state_of(
    setup: Setup, conversation_id: uuid.UUID
) -> tuple[ConversationState, bool, OutboxStatus, list[TimelineEventType]]:
    async with setup.sessions() as session:
        conversation = await session.get_one(Conversation, conversation_id)
        entry = (
            await session.scalars(
                select(OutboxEntry).where(OutboxEntry.conversation_id == conversation_id)
            )
        ).one()
        # The shipment's timeline, as the console shows it: TMS calls are filed by shipment.
        events = await session.scalars(
            select(TimelineEvent.type)
            .where(TimelineEvent.shipment_id == conversation.shipment_id)
            .order_by(TimelineEvent.id)
        )
        return conversation.state, conversation.needs_human, entry.status, list(events)


async def test_a_clean_write_resolves_the_conversation(make: Callable[..., Setup],
                                                       cipher: PiiCipher) -> None:  # fmt: skip
    setup = make()
    conversation_id = await queue(setup, cipher, Reattempt(date=TOMORROW, slot=Slot.MORNING))
    assert await setup.processor.drain(conversation_id, budget_s=10)
    state, needs_human, status, events = await state_of(setup, conversation_id)
    assert (state, needs_human, status) == (
        ConversationState.RESOLVED, False, OutboxStatus.DONE
    )  # fmt: skip
    assert TimelineEventType.OUTCOME_CONFIRMED in events
    assert len(setup.tms.writes) == 1


@pytest.mark.parametrize("fault", [Fault.LOST_RESPONSE, Fault.ERROR_AFTER])
async def test_a_write_whose_answer_was_lost_is_not_sent_twice(
    make: Callable[..., Setup], cipher: PiiCipher, fault: Fault
) -> None:
    # The write lands, but we never hear back. With the TMS's own dedupe off, a resend would
    # book a second time, so only our read-back can keep this at one.
    setup = make(fault, dedupe=False)
    conversation_id = await queue(setup, cipher, Reattempt(date=TOMORROW, slot=Slot.EVENING))
    assert await setup.processor.drain(conversation_id, budget_s=15)
    state, _, status, events = await state_of(setup, conversation_id)
    assert (state, status) == (ConversationState.RESOLVED, OutboxStatus.DONE)
    assert len(setup.tms.writes) == 1  # read back, found it, did not resend
    posts = [path for method, path, _ in setup.transport.requests if method == "POST"]
    assert len(posts) == 1
    # Every call and the reconcile are on the timeline.
    assert TimelineEventType.TMS_CALL in events
    assert TimelineEventType.TMS_RECONCILED in events
    assert events[-2:] == [TimelineEventType.OUTCOME_CONFIRMED, TimelineEventType.CLOSED]


async def test_a_refused_write_goes_to_a_human(make: Callable[..., Setup],
                                               cipher: PiiCipher) -> None:  # fmt: skip
    setup = make()
    sunday = date(2026, 12, 27)  # the client refuses it before sending anything
    conversation_id = await queue(setup, cipher, Reattempt(date=sunday, slot=Slot.MORNING))
    assert await setup.processor.drain(conversation_id, budget_s=10)
    state, needs_human, status, events = await state_of(setup, conversation_id)
    assert (state, needs_human, status) == (
        ConversationState.ESCALATED, True, OutboxStatus.DEAD
    )  # fmt: skip
    assert TimelineEventType.CLOSED in events
    assert setup.tms.writes == []


async def test_a_dead_senders_lease_runs_out_and_the_next_reads_back_first(
    make: Callable[..., Setup], cipher: PiiCipher
) -> None:
    setup = make()
    conversation_id = await queue(setup, cipher, ReturnToOrigin(reason="test"))
    # A sender claimed it, wrote it to the TMS, and died before recording anything.
    async with setup.sessions.begin() as session:
        entry = (
            await session.scalars(
                select(OutboxEntry).where(OutboxEntry.conversation_id == conversation_id)
            )
        ).one()
        entry.status = OutboxStatus.IN_PROGRESS
        entry.attempts = 1
        await session.execute(
            text("UPDATE outbox SET next_attempt_at = now() - interval '1 second' WHERE id = :id"),
            {"id": entry.id},
        )
        awb = setup.tms.ndrs[-1]["awb"]
    setup.tms.shipments[awb]["status"] = "RTO_CONFIRMED"  # the write that did land

    assert await setup.processor.drain(conversation_id, budget_s=10)
    state, _, status, _ = await state_of(setup, conversation_id)
    assert (state, status) == (ConversationState.RTO_CONFIRMED, OutboxStatus.DONE)
    assert [path for method, path, _ in setup.transport.requests if method == "POST"] == []


async def test_a_claimed_row_is_not_taken_by_a_second_sender(
    make: Callable[..., Setup], cipher: PiiCipher
) -> None:
    setup = make()
    conversation_id = await queue(setup, cipher, ReturnToOrigin(reason="test"))
    claimed = await setup.processor._claim(conversation_id)
    assert claimed is not None
    assert await setup.processor._claim(conversation_id) is None  # leased to the first


@pytest.mark.parametrize(
    ("status", "why"),
    [("RTO_CONFIRMED", "shipment_closed:RTO_CONFIRMED"), ("DELIVERED", "shipment_closed:DELIVERED"),
     ("REATTEMPT_SCHEDULED", "already_booked")],
)  # fmt: skip
async def test_a_reattempt_is_never_written_to_a_closed_or_booked_shipment(
    make: Callable[..., Setup], cipher: PiiCipher, status: str, why: str
) -> None:
    # The TMS itself would accept these, and book the courier twice or after a return.
    setup = make()
    conversation_id = await queue(setup, cipher, Reattempt(date=TOMORROW, slot=Slot.MORNING))
    setup.tms.shipments[setup.tms.ndrs[-1]["awb"]]["status"] = status
    assert await setup.processor.drain(conversation_id, budget_s=10)
    state, needs_human, outbox, _ = await state_of(setup, conversation_id)
    assert (state, needs_human, outbox) == (
        ConversationState.ESCALATED, True, OutboxStatus.CANCELLED
    )  # fmt: skip
    assert setup.tms.writes == []
    async with setup.sessions() as session:
        detail = await session.scalar(
            select(TimelineEvent.data["detail"].astext).where(
                TimelineEvent.conversation_id == conversation_id,
                TimelineEvent.type == TimelineEventType.CLOSED,
            )
        )
    assert detail == why


async def test_a_return_that_already_happened_is_done_without_a_write(
    make: Callable[..., Setup], cipher: PiiCipher
) -> None:
    setup = make()
    conversation_id = await queue(setup, cipher, ReturnToOrigin(reason="test"))
    setup.tms.shipments[setup.tms.ndrs[-1]["awb"]]["status"] = "RTO_CONFIRMED"
    assert await setup.processor.drain(conversation_id, budget_s=10)
    state, _, outbox, _ = await state_of(setup, conversation_id)
    assert (state, outbox) == (ConversationState.RTO_CONFIRMED, OutboxStatus.DONE)
    assert setup.tms.writes == []


async def test_dead_letters_are_listed_for_the_console(
    make: Callable[..., Setup], cipher: PiiCipher
) -> None:
    setup = make(*[Fault.ERROR_BEFORE] * 10)
    setup.processor = OutboxProcessor(
        setup.sessions, cipher, setup.processor._clients,
        OutboxConfig(retry_base_s=0, max_attempts=2),
    )  # fmt: skip
    conversation_id = await queue(setup, cipher, Reattempt(date=TOMORROW, slot=Slot.MORNING))
    await setup.processor.drain(conversation_id, budget_s=20)
    _, needs_human, outbox, _ = await state_of(setup, conversation_id)
    assert (outbox, needs_human) == (OutboxStatus.DEAD, True)
    async with setup.sessions() as session:
        dead = await OutboxRepository(session, cipher).dead_letters(limit=500)
    mine = [letter for letter in dead if letter.conversation_id == conversation_id]
    assert len(mine) == 1
    assert (mine[0].action.value, mine[0].attempts) == ("reattempt", 2)
    assert mine[0].reason and mine[0].at is not None


async def test_waiting_for_a_rate_limit_slot_is_not_a_failed_attempt(
    make: Callable[..., Setup], cipher: PiiCipher, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def full(self: RateLimiter, priority: Priority) -> float:
        return 60.0  # no slot inside any write's deadline

    monkeypatch.setattr(RateLimiter, "try_acquire", full)
    setup = make()
    conversation_id = await queue(setup, cipher, ReturnToOrigin(reason="test"))

    for _ in range(OutboxConfig().max_attempts + 2):
        assert await setup.processor.process_one(conversation_id)

    state, needs_human, status, _ = await state_of(setup, conversation_id)
    assert (state, needs_human, status) == (
        ConversationState.WRITING_BACK, False, OutboxStatus.PENDING
    )  # fmt: skip
    assert setup.tms.writes == []


async def test_no_read_is_spent_when_there_is_no_room_for_the_write_too(
    make: Callable[..., Setup], cipher: PiiCipher, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def one_slot(self: RateLimiter, priority: Priority) -> int:
        return 1

    monkeypatch.setattr(RateLimiter, "free", one_slot)
    setup = make()
    conversation_id = await queue(setup, cipher, ReturnToOrigin(reason="test"))

    assert await setup.processor.process_one(conversation_id)

    assert setup.transport.requests == []
    _, needs_human, status, _ = await state_of(setup, conversation_id)
    assert (needs_human, status) == (False, OutboxStatus.PENDING)
