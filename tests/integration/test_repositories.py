import json
import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import PiiCipher
from app.db.enums import Action, OutboxStatus, TimelineEventType
from app.db.models import Base, Conversation, NdrEvent, OutboxEntry, Shipment, TmsAccount
from app.db.repositories import (
    ConversationRepository,
    NdrRepository,
    OptOutRepository,
    OutboxRepository,
    TimelineRepository,
    TmsAccountRepository,
)
from tests.factories import ndr_event


async def count(session: AsyncSession, model: type[Base]) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def ndrs(session: AsyncSession, cipher: PiiCipher) -> NdrRepository:
    return NdrRepository(session, cipher)


@pytest.fixture
async def conversation(session: AsyncSession, ndrs: NdrRepository, account: int) -> Conversation:
    await ndrs.ingest(account, [ndr_event()])
    return (await session.scalars(select(Conversation))).one()


async def enqueue(
    session: AsyncSession,
    cipher: PiiCipher,
    conversation: Conversation,
    key: str,
    action: Action = Action.REATTEMPT,
) -> bool:
    return await OutboxRepository(session, cipher).enqueue(
        idempotency_key=key,
        ndr_event_id=conversation.ndr_event_id,
        conversation_id=conversation.id,
        action=action,
        payload={"date": "2026-12-22", "slot": "evening"},
    )


async def test_replayed_ndrs_create_nothing_new(
    session: AsyncSession, ndrs: NdrRepository, account: int
) -> None:
    events = [ndr_event(1), ndr_event(2)]
    assert await ndrs.ingest(account, [*events, ndr_event(1)]) == 2
    assert await ndrs.ingest(account, events) == 0
    assert await ndrs.ingest(account, []) == 0
    assert await count(session, NdrEvent) == await count(session, Conversation) == 2


async def test_second_attempt_opens_a_second_conversation_on_the_same_shipment(
    session: AsyncSession, ndrs: NdrRepository, account: int
) -> None:
    await ndrs.ingest(account, [ndr_event()])
    assert await ndrs.ingest(account, [ndr_event(ndr_id="NDR9", attempt_no=2)]) == 1
    assert await count(session, Shipment) == 1
    assert await count(session, Conversation) == 2


async def test_accounts_can_hold_the_same_awb(
    session: AsyncSession, cipher: PiiCipher, ndrs: NdrRepository, account: int
) -> None:
    other = await TmsAccountRepository(session, cipher).get_or_create("key-2", "Other")
    assert other != account
    assert await ndrs.ingest(account, [ndr_event()]) == 1
    assert await ndrs.ingest(other, [ndr_event()]) == 1


async def test_account_is_reused_and_its_key_is_encrypted(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    assert await TmsAccountRepository(session, cipher).get_or_create("key-1", "Again") == account
    stored = (await session.scalars(select(TmsAccount))).one()
    assert "key-1" not in (stored.api_key_encrypted, stored.api_key_hash)
    assert cipher.decrypt(stored.api_key_encrypted) == "key-1"


async def test_no_personal_data_is_stored_in_plain_text(
    session: AsyncSession, cipher: PiiCipher, conversation: Conversation
) -> None:
    dump = ""
    for table in Base.metadata.sorted_tables:
        rows = await session.scalars(text(f"SELECT row_to_json(t)::text FROM {table.name} t"))
        dump += "\n".join(rows)
    assert "AWB1" in dump
    for secret in ("9000000001", "Asha", "Testname", "Test Lane"):
        assert secret not in dump

    shipment = (await session.scalars(select(Shipment))).one()
    assert cipher.decrypt(shipment.phone_encrypted) == "9000000001"
    assert json.loads(cipher.decrypt(shipment.address_encrypted))["line1"] == "1, Test Lane"
    assert shipment.cod_amount_paise == 49900


async def test_outbox_queues_the_same_write_once(
    session: AsyncSession, cipher: PiiCipher, conversation: Conversation
) -> None:
    assert await enqueue(session, cipher, conversation, "k1") is True
    assert await enqueue(session, cipher, conversation, "k1") is False
    assert await count(session, OutboxEntry) == 1


async def test_database_rejects_a_duplicate_idempotency_key(
    session: AsyncSession, cipher: PiiCipher, conversation: Conversation
) -> None:
    await enqueue(session, cipher, conversation, "k1", Action.RTO)
    session.add(
        OutboxEntry(
            idempotency_key="k1",
            ndr_event_id=conversation.ndr_event_id,
            conversation_id=conversation.id,
            action=Action.RTO,
            payload_encrypted="x",
        )
    )
    with pytest.raises(IntegrityError, match="uq_outbox_idempotency_key"):
        await session.flush()


async def test_second_reattempt_for_one_ndr_is_rejected(
    session: AsyncSession, cipher: PiiCipher, conversation: Conversation
) -> None:
    await enqueue(session, cipher, conversation, "k1")
    assert await enqueue(session, cipher, conversation, "k2", Action.ADDRESS_UPDATE)
    with pytest.raises(IntegrityError, match="uq_outbox_one_reattempt_per_ndr"):
        async with session.begin_nested():
            await enqueue(session, cipher, conversation, "k3")

    first = (
        await session.scalars(select(OutboxEntry).where(OutboxEntry.idempotency_key == "k1"))
    ).one()
    first.status = OutboxStatus.DEAD
    await session.flush()
    with pytest.raises(IntegrityError, match="uq_outbox_one_reattempt_per_ndr"):
        async with session.begin_nested():
            await enqueue(session, cipher, conversation, "k3")

    first.status = OutboxStatus.CANCELLED
    await session.flush()
    assert await enqueue(session, cipher, conversation, "k3")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE timeline_events SET data = '{}'",
        "DELETE FROM timeline_events",
        "TRUNCATE timeline_events",
        "TRUNCATE conversations CASCADE",
    ],
)
async def test_timeline_cannot_be_changed(
    session: AsyncSession, conversation: Conversation, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="append-only"):
        async with session.begin_nested():
            await session.execute(text(statement))
    events = await TimelineRepository(session).for_shipment(conversation.shipment_id)
    assert [event.type for event in events] == [
        TimelineEventType.NDR_RECEIVED,
        TimelineEventType.CONVERSATION_CREATED,
    ]


async def test_timeline_pages_in_order(session: AsyncSession, conversation: Conversation) -> None:
    timeline = TimelineRepository(session)
    await timeline.append(conversation.shipment_id, TimelineEventType.CLOSED, {"n": 1})
    first = await timeline.for_shipment(conversation.shipment_id, limit=2)
    rest = await timeline.for_shipment(conversation.shipment_id, after_id=first[-1].id)
    assert [event.data for event in rest] == [{"n": 1}]


async def test_opt_out_covers_any_phone_format_within_one_account(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    other = await TmsAccountRepository(session, cipher).get_or_create("key-2", "Other")
    opt_outs = OptOutRepository(session, cipher)
    await opt_outs.add(account, "9876543210")
    await opt_outs.add(account, "+91 98765 43210")
    assert await opt_outs.is_opted_out(account, "09876543210")
    assert not await opt_outs.is_opted_out(account, "9876543211")
    assert not await opt_outs.is_opted_out(other, "9876543210")


async def test_recent_conversations_page_without_gaps_and_use_the_index(
    session: AsyncSession, ndrs: NdrRepository, account: int
) -> None:
    # All rows share one timestamp here, which is the hard case for paging.
    await ndrs.ingest(account, [ndr_event(n) for n in range(2000)])
    await session.execute(text("ANALYZE"))
    conversations = ConversationRepository(session)

    seen: list[uuid.UUID] = []
    before = None
    while page := await conversations.recent(limit=300, before=before):
        seen += [row.id for row in page]
        before = (page[-1].last_activity_at, page[-1].id)
    assert len(seen) == len(set(seen)) == 2000

    sql = conversations.recent_query(50, None).compile(
        dialect=postgresql.dialect(),  # type: ignore[no-untyped-call]
        compile_kwargs={"literal_binds": True},
    )
    plan = "\n".join(await session.scalars(text(f"EXPLAIN {sql}")))
    assert "ix_conversations_last_activity_at_id" in plan
    assert "Seq Scan on conversations" not in plan
