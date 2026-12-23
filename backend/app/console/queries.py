"""Read models for the console: the live list, one conversation, and the alerts.

Nothing here returns personal data unless it says so: the console shows the masked copy of
every message, and the real one only through `reveal`, which is logged.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import PiiCipher
from app.db.enums import ConversationState, Language, ReasonCode, Sender, TimelineEventType
from app.db.models import Brand, Conversation, Message, NdrEvent, Shipment
from app.db.repositories import TimelineRepository
from app.safety.pii import KnownPii, Vault, mask
from app.tms.dates import IST


@dataclass(frozen=True)
class Filters:
    brand: str | None = None
    reason_code: ReasonCode | None = None
    state: ConversationState | None = None
    language: Language | None = None
    needs_human: bool | None = None
    awb: str | None = None  # any part of it
    # Days in IST, both included, on when the NDR reached us.
    since: date | None = None
    until: date | None = None


def ist_start(day: date) -> datetime:
    return datetime.combine(day, time(), IST)


def apply_filters[*Ts](query: Select[*Ts], filters: Filters) -> Select[*Ts]:
    """`query` must already join Shipment, Brand and NdrEvent."""
    if filters.brand:
        query = query.where(Brand.name == filters.brand)
    if filters.reason_code:
        query = query.where(NdrEvent.reason_code == filters.reason_code)
    if filters.state:
        query = query.where(Conversation.state == filters.state)
    if filters.language:
        query = query.where(Conversation.language == filters.language)
    if filters.needs_human is not None:
        query = query.where(Conversation.needs_human.is_(filters.needs_human))
    if filters.awb:
        query = query.where(Shipment.awb.icontains(filters.awb, autoescape=True))
    if filters.since:
        query = query.where(Conversation.created_at >= ist_start(filters.since))
    if filters.until:
        query = query.where(Conversation.created_at < ist_start(filters.until + timedelta(days=1)))
    return query


def _joined[*Ts](query: Select[*Ts]) -> Select[*Ts]:
    return (
        query.join(Shipment, Shipment.id == Conversation.shipment_id)
        .join(Brand, Brand.id == Shipment.brand_id)
        .join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
    )


@dataclass(frozen=True)
class Row:
    id: uuid.UUID
    awb: str
    brand: str
    reason_code: ReasonCode
    attempt_no: int
    state: ConversationState
    language: Language | None
    needs_human: bool
    bot_paused: bool
    last_activity_at: datetime


@dataclass(frozen=True)
class Page:
    rows: list[Row]
    total: int
    # (last_activity_at, id) of the last row, when there are more.
    next_before: tuple[datetime, uuid.UUID] | None


def list_query(
    filters: Filters, limit: int, before: tuple[datetime, uuid.UUID] | None
) -> Select[*tuple[Any, ...]]:
    query = apply_filters(
        _joined(
            select(
                Conversation.id,
                Shipment.awb,
                Brand.name,
                NdrEvent.reason_code,
                NdrEvent.attempt_no,
                Conversation.state,
                Conversation.language,
                Conversation.needs_human,
                Conversation.bot_paused,
                Conversation.last_activity_at,
            ).select_from(Conversation)
        ),
        filters,
    )
    if before is not None:
        query = query.where(tuple_(Conversation.last_activity_at, Conversation.id) < before)
    return query.order_by(Conversation.last_activity_at.desc(), Conversation.id.desc()).limit(limit)


async def list_conversations(
    session: AsyncSession,
    filters: Filters,
    limit: int = 50,
    before: tuple[datetime, uuid.UUID] | None = None,
) -> Page:
    """Most recently active first."""
    found = [Row(*row) for row in await session.execute(list_query(filters, limit + 1, before))]
    total = await session.scalar(
        apply_filters(_joined(select(func.count()).select_from(Conversation)), filters)
    )
    rows = found[:limit]
    more = len(found) > limit
    return Page(rows, total or 0, (rows[-1].last_activity_at, rows[-1].id) if more else None)


async def brand_names(session: AsyncSession) -> list[str]:
    return list((await session.scalars(select(Brand.name).order_by(Brand.name))).all())


@dataclass(frozen=True)
class MaskedMessage:
    id: int
    sender: Sender
    text: str
    at: datetime


@dataclass(frozen=True)
class Event:
    id: int
    type: TimelineEventType
    at: datetime
    data: dict[str, Any]


@dataclass(frozen=True)
class ShipmentCard:
    awb: str
    brand: str
    reason_code: ReasonCode
    courier_remark: str
    attempt_no: int
    attempted_at: datetime
    cod_amount_paise: int
    payment_mode: str
    items: list[str]
    tms_status: str | None
    opted_out: bool
    city: str
    # Masked: enough to tell customers apart, not to reach them.
    customer_name: str
    phone: str
    address: str


@dataclass(frozen=True)
class Detail:
    id: uuid.UUID
    state: ConversationState
    language: Language | None
    needs_human: bool
    bot_paused: bool
    assigned_to: str | None
    shipment: ShipmentCard
    messages: list[MaskedMessage]
    timeline: list[Event]


@dataclass(frozen=True)
class Revealed:
    customer_name: str
    phone: str
    address: str
    messages: list[MaskedMessage]  # the real text, despite the name of the type


def _mask_name(name: str) -> str:
    return " ".join(f"{part[0]}•••" for part in name.split()) or "•••"


def _mask_phone(phone: str) -> str:
    return f"••••••{phone[-4:]}"


def _mask_address(city: str, pincode: str) -> str:
    return f"•••, {city} {pincode[:2]}••••"


async def _row(
    session: AsyncSession, conversation_id: uuid.UUID
) -> tuple[Conversation, Shipment, NdrEvent, str] | None:
    row = (
        await session.execute(
            _joined(
                select(Conversation, Shipment, NdrEvent, Brand.name).select_from(Conversation)
            ).where(Conversation.id == conversation_id)
        )
    ).first()
    return None if row is None else (row[0], row[1], row[2], row[3])


async def conversation_detail(
    session: AsyncSession, cipher: PiiCipher, conversation_id: uuid.UUID
) -> Detail | None:
    found = await _row(session, conversation_id)
    if found is None:
        return None
    conversation, shipment, ndr, brand = found
    name = cipher.decrypt(shipment.customer_name_encrypted)
    phone = cipher.decrypt(shipment.phone_encrypted)
    address: dict[str, Any] = json.loads(cipher.decrypt(shipment.address_encrypted))
    known = KnownPii(
        name=name,
        phone=phone,
        address_parts=tuple(str(address[k]) for k in ("line1", "landmark") if address.get(k)),
    )
    messages = await session.execute(
        select(Message.id, Message.sender, Message.masked_text, Message.created_at)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id)
        .limit(500)
    )
    events = await TimelineRepository(session).for_shipment(shipment.id, limit=500)
    return Detail(
        id=conversation.id,
        state=conversation.state,
        language=conversation.language,
        needs_human=conversation.needs_human,
        bot_paused=conversation.bot_paused,
        assigned_to=conversation.assigned_to,
        shipment=ShipmentCard(
            awb=shipment.awb,
            brand=brand,
            reason_code=ndr.reason_code,
            # Free text from the courier: it could hold a name or a number.
            courier_remark=mask(ndr.courier_remark, known, Vault()),
            attempt_no=ndr.attempt_no,
            attempted_at=ndr.attempted_at,
            cod_amount_paise=shipment.cod_amount_paise,
            payment_mode=shipment.payment_mode,
            items=[str(item.get("name", "")) for item in shipment.items],
            tms_status=shipment.tms_status,
            opted_out=shipment.opted_out_at is not None,
            city=shipment.city,
            customer_name=_mask_name(name),
            phone=_mask_phone(phone),
            address=_mask_address(shipment.city, shipment.pincode),
        ),
        messages=[MaskedMessage(*row) for row in messages.all()],
        timeline=[Event(e.id, e.type, e.created_at, e.data) for e in events],
    )


async def reveal(
    session: AsyncSession, cipher: PiiCipher, conversation_id: uuid.UUID, by: str
) -> Revealed | None:
    """The customer's real details and messages. Writes who looked on the timeline first; the
    caller commits, and must do so before showing anything."""
    found = await _row(session, conversation_id)
    if found is None:
        return None
    _, shipment, _, _ = found
    await TimelineRepository(session).append(
        shipment.id, TimelineEventType.PII_REVEALED, {"by": by}, conversation_id
    )
    address: dict[str, Any] = json.loads(cipher.decrypt(shipment.address_encrypted))
    parts = (address.get(k) for k in ("line1", "landmark", "city", "pincode"))
    messages = await session.execute(
        select(Message.id, Message.sender, Message.text_encrypted, Message.created_at)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id)
        .limit(500)
    )
    return Revealed(
        customer_name=cipher.decrypt(shipment.customer_name_encrypted),
        phone=cipher.decrypt(shipment.phone_encrypted),
        address=", ".join(str(part) for part in parts if part),
        messages=[
            MaskedMessage(id, sender, cipher.decrypt(text), at)
            for id, sender, text, at in messages.all()
        ],
    )
