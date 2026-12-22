"""Opt-out, abuse close, the send gate and the output guard, against a real database."""

import json
import uuid

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.templates import TEMPLATES, Template
from app.core.security import PiiCipher
from app.db.enums import Action, ConversationState, Language, Sender, TimelineEventType
from app.db.models import Conversation, OutboxEntry, Shipment, TimelineEvent
from app.db.repositories import NdrRepository
from app.safety.pii import PiiVault, Vault, mask
from app.safety.service import SafetyService
from tests.factories import ndr_event


async def conversation_for(
    session: AsyncSession, cipher: PiiCipher, account: int, number: int, **overrides: object
) -> Conversation:
    await NdrRepository(session, cipher).ingest(account, [ndr_event(number, **overrides)])
    return (
        await session.scalars(
            select(Conversation)
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .where(Shipment.awb == f"AWB{number}")
        )
    ).one()


async def events(session: AsyncSession, conversation: Conversation) -> list[TimelineEvent]:
    rows = await session.scalars(
        select(TimelineEvent)
        .where(TimelineEvent.conversation_id == conversation.id)
        .order_by(TimelineEvent.id)
    )
    return list(rows)


async def open_conversation(session: AsyncSession, conversation: Conversation) -> None:
    conversation.state = ConversationState.COLLECTING
    conversation.language = Language.HI
    await session.flush()


async def test_opt_out_records_everything_once(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    conversation = await conversation_for(session, cipher, account, 1)
    await open_conversation(session, conversation)
    conversation.reminder_due_at = conversation.last_activity_at
    safety = SafetyService(session, cipher)

    reply = await safety.opt_out(conversation.id)

    assert reply == TEMPLATES[Template.OPT_OUT_CONFIRMED][Language.HI]
    await session.refresh(conversation)
    assert conversation.state is ConversationState.OPTED_OUT
    assert conversation.reminder_due_at is None  # the reminder is cancelled
    outbox = (
        await session.scalars(
            select(OutboxEntry).where(OutboxEntry.conversation_id == conversation.id)
        )
    ).all()
    assert [entry.action for entry in outbox] == [Action.OPT_OUT]  # the TMS hears too
    assert json.loads(cipher.decrypt(outbox[0].payload_encrypted)) == {}
    assert [e.type for e in await events(session, conversation)][-1] is TimelineEventType.OPTED_OUT

    # Confirmed once: a second STOP gets no reply and no second write.
    assert await safety.opt_out(conversation.id) is None
    writes = await session.scalar(
        select(func.count()).where(OutboxEntry.conversation_id == conversation.id)
    )
    assert writes == 1


async def test_after_opt_out_nothing_more_is_sent(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    conversation = await conversation_for(session, cipher, account, 2)
    await open_conversation(session, conversation)
    safety = SafetyService(session, cipher)
    assert await safety.may_send(conversation.id, Sender.BOT)

    await safety.opt_out(conversation.id)

    for sender in (Sender.BOT, Sender.HUMAN):  # bot replies, reminders and the desk alike
        assert not await safety.may_send(conversation.id, sender)


async def test_opt_out_leaves_the_customers_other_parcels_alone(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    # Per shipment, like the TMS: the sandbox gives every NDR it makes the same phone.
    phone = "9811111111"
    first = await conversation_for(
        session, cipher, account, 3, customer={"name": "Test One", "phone": phone}
    )
    second = await conversation_for(
        session, cipher, account, 4, customer={"name": "Test One", "phone": phone}
    )
    await open_conversation(session, first)
    safety = SafetyService(session, cipher)

    await safety.opt_out(first.id)

    assert await safety.is_opted_out(first.id)
    assert not await safety.is_opted_out(second.id)  # same phone, another parcel
    assert await safety.may_send(second.id, Sender.HUMAN)
    second.state = ConversationState.COLLECTING
    await session.flush()
    assert await safety.may_send(second.id, Sender.BOT)


async def test_opt_out_covers_later_attempts_of_the_same_parcel(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    first = await conversation_for(session, cipher, account, 8)
    await open_conversation(session, first)
    safety = SafetyService(session, cipher)
    await safety.opt_out(first.id)
    shipment = await session.get(Shipment, first.shipment_id)
    assert shipment is not None and shipment.opted_out_at is not None

    await NdrRepository(session, cipher).ingest(
        account, [ndr_event(8, ndr_id="NDR8-2", attempt_no=2)]
    )
    later = (
        await session.scalars(
            select(Conversation).where(
                Conversation.shipment_id == first.shipment_id, Conversation.id != first.id
            )
        )
    ).one()

    assert await safety.is_opted_out(later.id)  # still NEW, never opened
    for sender in (Sender.BOT, Sender.HUMAN):
        assert not await safety.may_send(later.id, sender)


async def test_opt_out_works_even_after_the_outcome(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    conversation = await conversation_for(session, cipher, account, 6)
    conversation.state = ConversationState.RESOLVED
    await session.flush()
    assert await SafetyService(session, cipher).opt_out(conversation.id) is not None


async def test_first_abusive_message_closes_politely_for_a_human(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    conversation = await conversation_for(session, cipher, account, 7)
    await open_conversation(session, conversation)
    safety = SafetyService(session, cipher)

    reply = await safety.close_for_abuse(conversation.id)

    assert reply == TEMPLATES[Template.ABUSE_CLOSE][Language.HI]
    await session.refresh(conversation)
    assert (conversation.state, conversation.needs_human) == (ConversationState.CLOSED_ABUSE, True)
    closed = (await events(session, conversation))[-1]
    assert (closed.type, closed.data) == (TimelineEventType.CLOSED, {"reason": "abuse"})
    outbox = await session.scalar(
        select(OutboxEntry.id).where(OutboxEntry.conversation_id == conversation.id)
    )
    assert outbox is None  # abuse writes nothing to the TMS
    assert not await safety.may_send(conversation.id, Sender.BOT)
    assert await safety.may_send(conversation.id, Sender.HUMAN)  # the desk can still reply
    assert await safety.close_for_abuse(conversation.id) is None  # once only


async def test_paused_bot_stays_quiet(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    conversation = await conversation_for(session, cipher, account, 8)
    conversation.bot_paused = True
    await session.flush()
    safety = SafetyService(session, cipher)
    assert not await safety.may_send(conversation.id, Sender.BOT)
    assert await safety.may_send(conversation.id, Sender.HUMAN)


@pytest.mark.parametrize(
    ("text", "language", "blocked"),
    [
        ("We'll refund you in full.", Language.EN, True),
        ("आपको छूट मिलेगी।", Language.HI, True),
        ("Your COD amount is ₹499.", Language.EN, False),
    ],
)
async def test_guard_replaces_promises_and_records_the_block(
    session: AsyncSession,
    cipher: PiiCipher,
    account: int,
    text: str,
    language: Language,
    blocked: bool,
) -> None:
    conversation = await conversation_for(session, cipher, account, 9)
    sent = await SafetyService(session, cipher).guard_outbound(conversation.id, text, language)
    timeline = await events(session, conversation)
    if blocked:
        assert sent == TEMPLATES[Template.SAFE_FALLBACK][language]
        assert timeline[-1].type is TimelineEventType.GUARD_BLOCKED
        assert text not in json.dumps(timeline[-1].data, ensure_ascii=False)
    else:
        assert sent == text
        assert all(e.type is not TimelineEventType.GUARD_BLOCKED for e in timeline)


async def test_the_vault_is_encrypted_and_survives_turns(redis: Redis, cipher: PiiCipher) -> None:
    conversation_id = uuid.uuid4()
    store = PiiVault(redis, cipher)
    vault = Vault()
    mask("call 9812345678", vault=vault)
    await store.save(conversation_id, vault)

    raw = await redis.hgetall(f"pii:vault:{conversation_id}")
    assert "9812345678" not in json.dumps(raw)
    assert 0 < await redis.ttl(f"pii:vault:{conversation_id}") <= 30 * 24 * 3600

    later = await store.load(conversation_id)
    assert mask("9812345678 again", vault=later) == "<PHONE_1> again"
    assert (await store.load(uuid.uuid4())).tokens == {}
    await redis.delete(f"pii:vault:{conversation_id}")


async def test_a_handoff_message_still_respects_opt_out_and_pause(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    conversation = await conversation_for(session, cipher, account, 9)
    conversation.state = ConversationState.ESCALATED
    await session.flush()
    safety = SafetyService(session, cipher)
    assert not await safety.may_send(conversation.id, Sender.BOT)  # the bot is quiet now
    assert await safety.may_send(conversation.id, Sender.BOT, handoff=True)  # but says why once

    conversation.bot_paused = True
    await session.flush()
    assert not await safety.may_send(conversation.id, Sender.BOT, handoff=True)

    conversation.bot_paused = False
    conversation.state = ConversationState.COLLECTING
    await session.flush()
    await safety.opt_out(conversation.id)
    assert not await safety.may_send(conversation.id, Sender.BOT, handoff=True)
