"""All database access. Repositories never commit: the caller owns the transaction."""

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import PiiCipher
from app.db.enums import (
    Action,
    ConversationState,
    Direction,
    Language,
    OutboxStatus,
    ReasonCode,
    Sender,
    TimelineEventType,
)
from app.db.models import (
    Brand,
    Conversation,
    LlmCall,
    Message,
    NdrEvent,
    OutboxEntry,
    Outcome,
    Shipment,
    TimelineEvent,
    TmsAccount,
)
from app.llm.types import CallRecord
from app.tms.models import NdrEventPayload
from app.tms.priority import contact_priority


class TmsAccountRepository:
    def __init__(self, session: AsyncSession, cipher: PiiCipher) -> None:
        self._session = session
        self._cipher = cipher

    async def find(self, api_key: str) -> int | None:
        key_hash = self._cipher.api_key_hash(api_key)
        return await self._session.scalar(
            select(TmsAccount.id).where(TmsAccount.api_key_hash == key_hash)
        )

    async def get_or_create(self, api_key: str, label: str) -> int:
        key_hash = self._cipher.api_key_hash(api_key)
        await self._session.execute(
            insert(TmsAccount)
            .values(
                label=label,
                api_key_hash=key_hash,
                api_key_encrypted=self._cipher.encrypt(api_key),
            )
            .on_conflict_do_nothing(index_elements=["api_key_hash"])
        )
        result = await self._session.execute(
            select(TmsAccount.id).where(TmsAccount.api_key_hash == key_hash)
        )
        return result.scalar_one()


class NdrRepository:
    def __init__(self, session: AsyncSession, cipher: PiiCipher) -> None:
        self._session = session
        self._cipher = cipher

    async def unseen(
        self, tms_account_id: int, events: Sequence[NdrEventPayload]
    ) -> list[NdrEventPayload]:
        """The events we haven't stored, in the same order."""
        rows = await self._session.execute(
            select(Shipment.awb, NdrEvent.attempt_no)
            .join(NdrEvent, NdrEvent.shipment_id == Shipment.id)
            .where(
                Shipment.tms_account_id == tms_account_id,
                Shipment.awb.in_({event.awb for event in events}),
            )
        )
        known = {(awb, attempt_no) for awb, attempt_no in rows}
        return [event for event in events if (event.awb, event.attempt_no) not in known]

    async def ingest(self, tms_account_id: int, events: Sequence[NdrEventPayload]) -> int:
        """Store new NDRs, each with one conversation. Returns how many were new.

        Safe to repeat: an (awb, attempt_no) that is already stored is skipped. Shipment
        details we already hold are kept, so a replayed event can't undo a correction.
        """
        if not events:
            return 0
        brand_ids = await self._brand_ids({event.brand for event in events})
        shipment_ids = await self._shipment_ids(tms_account_id, events, brand_ids)

        unique = {(shipment_ids[event.awb], event.attempt_no): event for event in events}
        inserted = await self._session.execute(
            insert(NdrEvent)
            .on_conflict_do_nothing(index_elements=["shipment_id", "attempt_no"])
            .returning(NdrEvent.id, NdrEvent.shipment_id, NdrEvent.attempt_no),
            [
                {
                    "shipment_id": shipment_id,
                    "external_id": event.ndr_id,
                    "reason_code": event.reason_code,
                    "courier_remark": event.courier_remark,
                    "attempt_no": attempt_no,
                    "attempted_at": event.attempted_at,
                    "raw_payload_encrypted": self._cipher.encrypt(event.model_dump_json()),
                }
                for (shipment_id, attempt_no), event in sorted(unique.items(), key=lambda i: i[0])
            ],
        )
        new = inserted.all()
        if new:
            await self._open_conversations(
                [(event_id, shipment, unique[shipment, no]) for event_id, shipment, no in new]
            )
        return len(new)

    async def _open_conversations(self, new: Sequence[tuple[int, int, NdrEventPayload]]) -> None:
        conversations: list[dict[str, Any]] = []
        timeline: list[dict[str, Any]] = []
        for event_id, shipment_id, event in new:
            conversation_id = uuid.uuid4()
            conversations.append(
                {
                    "id": conversation_id,
                    "ndr_event_id": event_id,
                    "shipment_id": shipment_id,
                    "priority": contact_priority(event),
                }
            )
            for event_type, data in (
                (TimelineEventType.NDR_RECEIVED, {"reason_code": event.reason_code.value}),
                (TimelineEventType.CONVERSATION_CREATED, {}),
            ):
                timeline.append(
                    {
                        "shipment_id": shipment_id,
                        "conversation_id": conversation_id,
                        "type": event_type,
                        "data": data,
                    }
                )
        await self._session.execute(insert(Conversation), conversations)
        await self._session.execute(insert(TimelineEvent), timeline)

    async def _brand_ids(self, names: set[str]) -> dict[str, int]:
        # Sorted, so concurrent ingests take row locks in the same order.
        await self._session.execute(
            insert(Brand).on_conflict_do_nothing(index_elements=["name"]),
            [{"name": name} for name in sorted(names)],
        )
        rows = await self._session.execute(select(Brand).where(Brand.name.in_(names)))
        return {brand.name: brand.id for brand in rows.scalars()}

    async def _shipment_ids(
        self, tms_account_id: int, events: Sequence[NdrEventPayload], brand_ids: dict[str, int]
    ) -> dict[str, int]:
        by_awb = {event.awb: event for event in events}
        await self._session.execute(
            insert(Shipment).on_conflict_do_nothing(index_elements=["tms_account_id", "awb"]),
            [
                {
                    "tms_account_id": tms_account_id,
                    "brand_id": brand_ids[event.brand],
                    "awb": awb,
                    "phone_hash": self._cipher.phone_hash(event.customer.phone),
                    "phone_encrypted": self._cipher.encrypt(event.customer.phone),
                    "customer_name_encrypted": self._cipher.encrypt(event.customer.name),
                    "address_encrypted": self._cipher.encrypt(event.address.model_dump_json()),
                    "city": event.address.city,
                    "pincode": event.address.pincode,
                    "cod_amount_paise": event.cod_amount * 100,
                    "payment_mode": event.payment_mode,
                    "preferred_language": event.customer.preferred_language,
                    "items": event.items,
                }
                for awb, event in sorted(by_awb.items())
            ],
        )
        rows = await self._session.execute(
            select(Shipment.awb, Shipment.id).where(
                Shipment.tms_account_id == tms_account_id, Shipment.awb.in_(by_awb)
            )
        )
        return {awb: shipment_id for awb, shipment_id in rows}


class ShipmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def id_for(self, tms_account_id: int, awb: str) -> int | None:
        return await self._session.scalar(
            select(Shipment.id).where(
                Shipment.tms_account_id == tms_account_id, Shipment.awb == awb
            )
        )

    async def ids_for_awb(self, awb: str) -> list[int]:
        """Every tenant's shipment with this AWB, newest first (sandbox AWBs rarely repeat)."""
        rows = await self._session.scalars(
            select(Shipment.id).where(Shipment.awb == awb).order_by(Shipment.id.desc())
        )
        return list(rows.all())


@dataclass(frozen=True)
class ConversationSummary:
    id: uuid.UUID
    awb: str
    brand: str
    reason_code: ReasonCode
    attempt_no: int
    state: ConversationState
    language: Language | None
    needs_human: bool
    last_activity_at: datetime


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def to_contact(self, tms_account_id: int, limit: int) -> Sequence[Conversation]:
        """Conversations nobody has started, most urgent first, then oldest first."""
        rows = await self._session.scalars(
            select(Conversation)
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .where(
                Conversation.state == ConversationState.NEW,
                Conversation.bot_paused.is_(False),
                Shipment.tms_account_id == tms_account_id,
            )
            .order_by(Conversation.priority.desc(), Conversation.ndr_event_id)
            .limit(limit)
        )
        return rows.all()

    @staticmethod
    def recent_query(
        limit: int, before: tuple[datetime, uuid.UUID] | None
    ) -> Select[*tuple[Any, ...]]:
        query = (
            select(
                Conversation.id,
                Shipment.awb,
                Brand.name,
                NdrEvent.reason_code,
                NdrEvent.attempt_no,
                Conversation.state,
                Conversation.language,
                Conversation.needs_human,
                Conversation.last_activity_at,
            )
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .join(Brand, Brand.id == Shipment.brand_id)
            .join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
            .order_by(Conversation.last_activity_at.desc(), Conversation.id.desc())
            .limit(limit)
        )
        if before is not None:
            query = query.where(tuple_(Conversation.last_activity_at, Conversation.id) < before)
        return query

    async def recent(
        self, limit: int = 50, before: tuple[datetime, uuid.UUID] | None = None
    ) -> list[ConversationSummary]:
        """Most recently active first. Pass the last row's (last_activity_at, id) to page."""
        rows = await self._session.execute(self.recent_query(limit, before))
        return [ConversationSummary(*row) for row in rows]


@dataclass(frozen=True)
class DeadLetter:
    outbox_id: int
    conversation_id: uuid.UUID
    awb: str
    action: Action
    attempts: int
    reason: str | None
    at: datetime | None


class OutboxRepository:
    def __init__(self, session: AsyncSession, cipher: PiiCipher) -> None:
        self._session = session
        self._cipher = cipher

    async def enqueue(
        self,
        *,
        idempotency_key: str,
        ndr_event_id: int,
        conversation_id: uuid.UUID,
        action: Action,
        payload: dict[str, Any],
        outcome_id: int | None = None,
    ) -> bool:
        """Queue a TMS write. Returns False if this exact write is already queued.

        Raises IntegrityError for a second, different re-attempt on the same NDR.
        """
        inserted = await self._session.execute(
            insert(OutboxEntry)
            .values(
                idempotency_key=idempotency_key,
                ndr_event_id=ndr_event_id,
                conversation_id=conversation_id,
                outcome_id=outcome_id,
                action=action,
                payload_encrypted=self._cipher.encrypt(json.dumps(payload, ensure_ascii=False)),
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(OutboxEntry.id)
        )
        return inserted.scalar_one_or_none() is not None

    async def last_status(self, conversation_id: uuid.UUID) -> OutboxStatus | None:
        return await self._session.scalar(
            select(OutboxEntry.status)
            .where(OutboxEntry.conversation_id == conversation_id)
            .order_by(OutboxEntry.id.desc())
            .limit(1)
        )

    async def dead_letters(self, limit: int = 50) -> Sequence[DeadLetter]:
        """Writes that were given up on, newest first: for the console's alert list."""
        rows = await self._session.execute(
            select(
                OutboxEntry.id,
                OutboxEntry.conversation_id,
                Shipment.awb,
                OutboxEntry.action,
                OutboxEntry.attempts,
                OutboxEntry.last_error,
                OutboxEntry.completed_at,
            )
            .join(Conversation, Conversation.id == OutboxEntry.conversation_id)
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .where(OutboxEntry.status == OutboxStatus.DEAD)
            .order_by(OutboxEntry.completed_at.desc(), OutboxEntry.id.desc())
            .limit(limit)
        )
        return [DeadLetter(*row) for row in rows.all()]


class TimelineRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(
        self,
        shipment_id: int,
        event_type: TimelineEventType,
        data: dict[str, Any] | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> None:
        """`data` is stored in plain text, so it must not contain personal data."""
        await self._session.execute(
            insert(TimelineEvent).values(
                shipment_id=shipment_id,
                conversation_id=conversation_id,
                type=event_type,
                data=data or {},
            )
        )

    async def for_shipment(
        self, shipment_id: int, limit: int = 100, after_id: int = 0
    ) -> Sequence[TimelineEvent]:
        """Oldest first. Pass the last row's id to page."""
        rows = await self._session.scalars(
            select(TimelineEvent)
            .where(TimelineEvent.shipment_id == shipment_id, TimelineEvent.id > after_id)
            .order_by(TimelineEvent.id)
            .limit(limit)
        )
        return rows.all()


class LlmCallRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, records: Sequence[CallRecord]) -> None:
        """Store every attempt of a request. Records hold no key and no message text."""
        if not records:
            return
        await self._session.execute(
            insert(LlmCall),
            [
                {
                    "request_id": r.request_id,
                    "attempt": r.attempt,
                    "conversation_id": r.conversation_id,
                    "provider": r.provider,
                    "model": r.model,
                    "key_id": r.key_id,
                    "status": r.status.value,
                    "input_tokens": r.input_tokens,
                    "output_tokens": r.output_tokens,
                    "cost_usd": r.cost_usd,
                    "latency_ms": r.latency_ms,
                }
                for r in records
            ],
        )


@dataclass(frozen=True)
class StoredMessage:
    id: int
    sender: Sender
    text: str
    at: datetime


class MessageRepository:
    def __init__(self, session: AsyncSession, cipher: PiiCipher) -> None:
        self._session = session
        self._cipher = cipher

    async def add(
        self,
        conversation_id: uuid.UUID,
        direction: Direction,
        sender: Sender,
        text: str,
        masked_text: str,
        language: Language | None,
        latency_ms: int | None = None,
    ) -> int:
        """`masked_text` is kept in plain text for the console and evals: mask it first.
        Returns the message id."""
        message = Message(
            conversation_id=conversation_id,
            direction=direction,
            sender=sender,
            text_encrypted=self._cipher.encrypt(text),
            masked_text=masked_text,
            language=language,
            latency_ms=latency_ms,
        )
        self._session.add(message)
        await self._session.flush()
        return message.id

    async def since(
        self, conversation_id: uuid.UUID, after_id: int = 0, limit: int = 200
    ) -> list[StoredMessage]:
        """Oldest first, decrypted: only for the customer's own chat and the console."""
        rows = await self._session.execute(
            select(Message.id, Message.sender, Message.text_encrypted, Message.created_at)
            .where(Message.conversation_id == conversation_id, Message.id > after_id)
            .order_by(Message.id)
            .limit(limit)
        )
        return [
            StoredMessage(id, sender, self._cipher.decrypt(text), at)
            for id, sender, text, at in rows.all()
        ]

    async def last_outbound(self, conversation_id: uuid.UUID) -> str | None:
        encrypted = await self._session.scalar(
            select(Message.text_encrypted)
            .where(Message.conversation_id == conversation_id, Message.direction == Direction.OUT)
            .order_by(Message.id.desc())
            .limit(1)
        )
        return self._cipher.decrypt(encrypted) if encrypted else None


class OutcomeRepository:
    def __init__(self, session: AsyncSession, cipher: PiiCipher) -> None:
        self._session = session
        self._cipher = cipher

    async def add_confirmed(
        self, conversation_id: uuid.UUID, action: Action, payload: dict[str, Any], at: datetime
    ) -> int:
        outcome = Outcome(
            conversation_id=conversation_id,
            action=action,
            payload_encrypted=self._cipher.encrypt(json.dumps(payload, ensure_ascii=False)),
            confirmed_at=at,
        )
        self._session.add(outcome)
        await self._session.flush()
        return outcome.id
