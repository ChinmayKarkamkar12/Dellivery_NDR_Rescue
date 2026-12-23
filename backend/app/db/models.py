"""Database schema.

Columns ending in `_encrypted` hold PiiCipher tokens. Everything else must be free of phone
numbers, names and street addresses, including JSON columns.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db.enums import (
    Action,
    ConversationState,
    Direction,
    Language,
    OutboxStatus,
    ReasonCode,
    Sender,
    TimelineEventType,
    Tone,
)


def _enum(enum: type[StrEnum], name: str) -> Enum:
    """Text plus a named check: simpler to migrate than a native Postgres enum."""
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=40,
        values_callable=lambda members: [member.value for member in members],
    )


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012 - read by SQLAlchemy
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[str]: JSONB,
        str: Text,
        Language: _enum(Language, "language"),
        ReasonCode: _enum(ReasonCode, "reason_code"),
        Tone: _enum(Tone, "tone"),
        Action: _enum(Action, "action"),
        ConversationState: _enum(ConversationState, "state"),
        Direction: _enum(Direction, "direction"),
        Sender: _enum(Sender, "sender"),
        OutboxStatus: _enum(OutboxStatus, "status"),
        TimelineEventType: Enum(
            TimelineEventType,
            native_enum=False,
            create_constraint=False,
            length=40,
            values_callable=lambda members: [member.value for member in members],
        ),
    }


class BigIntId:
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)


class CreatedAt:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class TmsAccount(BigIntId, CreatedAt, Base):
    """One TMS API key. AWBs, rate limits and opt-outs are all scoped to an account."""

    __tablename__ = "tms_accounts"

    label: Mapped[str]
    api_key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    api_key_encrypted: Mapped[str]


class Brand(BigIntId, CreatedAt, Base):
    __tablename__ = "brands"

    name: Mapped[str] = mapped_column(unique=True)
    tone: Mapped[Tone] = mapped_column(server_default=Tone.FRIENDLY.value)
    allowed_actions: Mapped[list[str]] = mapped_column(
        server_default=text("""'["reattempt","address_update","prepaid","rto","opt_out"]'""")
    )
    languages: Mapped[list[str]] = mapped_column(
        server_default=text("""'["en","hi","hinglish","ta"]'""")
    )
    display_name: Mapped[str | None]
    reminder_delay_s: Mapped[int | None]  # None: the deployment's default
    max_reattempt_days: Mapped[int] = mapped_column(server_default=text("3"))


class BrandConfigChange(BigIntId, CreatedAt, Base):
    """Who changed a brand's settings, from what to what."""

    __tablename__ = "brand_config_changes"

    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"), index=True)
    changed_by: Mapped[str]
    before: Mapped[dict[str, Any]]
    after: Mapped[dict[str, Any]]


class Shipment(BigIntId, CreatedAt, Base):
    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("tms_account_id", "awb"),
        Index(None, "awb"),
        Index(None, "brand_id", "tms_status"),
        CheckConstraint("cod_amount_paise >= 0", name="cod_amount_not_negative"),
    )

    tms_account_id: Mapped[int] = mapped_column(ForeignKey("tms_accounts.id"))
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"))
    awb: Mapped[str]
    phone_hash: Mapped[str] = mapped_column(String(64))
    phone_encrypted: Mapped[str]
    customer_name_encrypted: Mapped[str]
    address_encrypted: Mapped[str]  # JSON: line1, city, pincode, landmark
    city: Mapped[str]
    pincode: Mapped[str] = mapped_column(String(6))
    cod_amount_paise: Mapped[int]
    payment_mode: Mapped[str]
    preferred_language: Mapped[Language | None]
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    tms_status: Mapped[str | None]  # the TMS's own value, unknown until first read
    # Set when the customer sends STOP on any of this parcel's conversations. Per shipment, like
    # the TMS: their other parcels are unaffected.
    opted_out_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class NdrEvent(BigIntId, Base):
    __tablename__ = "ndr_events"
    __table_args__ = (
        UniqueConstraint("shipment_id", "attempt_no"),
        CheckConstraint("attempt_no > 0", name="attempt_no_positive"),
    )

    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"))
    external_id: Mapped[str]
    reason_code: Mapped[ReasonCode]
    courier_remark: Mapped[str]
    attempt_no: Mapped[int]
    attempted_at: Mapped[datetime]
    raw_payload_encrypted: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Conversation(CreatedAt, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index(None, "state", "reminder_due_at"),
        Index(None, "last_activity_at", "id"),
        Index(None, "shipment_id"),
        Index(
            "ix_conversations_to_contact",
            text("priority DESC"),
            "ndr_event_id",
            postgresql_where=text("state = 'NEW'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    ndr_event_id: Mapped[int] = mapped_column(ForeignKey("ndr_events.id"), unique=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"))
    state: Mapped[ConversationState] = mapped_column(server_default=ConversationState.NEW.value)
    # See contact_priority. Higher first.
    priority: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    language: Mapped[Language | None]
    needs_human: Mapped[bool] = mapped_column(server_default=text("false"))
    bot_paused: Mapped[bool] = mapped_column(server_default=text("false"))
    assigned_to: Mapped[str | None]
    reminder_due_at: Mapped[datetime | None]
    reminder_sent_at: Mapped[datetime | None]
    draft_encrypted: Mapped[str | None]  # JSON of app.agent.policy.Draft
    last_activity_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Message(BigIntId, CreatedAt, Base):
    __tablename__ = "messages"
    __table_args__ = (Index(None, "conversation_id", "id"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    direction: Mapped[Direction]
    sender: Mapped[Sender]
    text_encrypted: Mapped[str]
    masked_text: Mapped[str]
    language: Mapped[Language | None]
    latency_ms: Mapped[int | None]


class Outcome(BigIntId, CreatedAt, Base):
    __tablename__ = "outcomes"
    __table_args__ = (Index(None, "conversation_id"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    action: Mapped[Action]
    payload_encrypted: Mapped[str]
    confirmed_at: Mapped[datetime | None]


class OutboxEntry(BigIntId, CreatedAt, Base):
    """A TMS write waiting to happen, or the record that it did."""

    __tablename__ = "outbox"
    __table_args__ = (
        Index(None, "status", "next_attempt_at"),
        Index(None, "conversation_id"),
        # The TMS can't change or cancel a re-attempt, so there may be only one per NDR.
        # Dead rows count too, because their write may have gone through.
        Index(
            "uq_outbox_one_reattempt_per_ndr",
            "ndr_event_id",
            unique=True,
            postgresql_where=text("action = 'reattempt' AND status <> 'cancelled'"),
        ),
    )

    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    ndr_event_id: Mapped[int] = mapped_column(ForeignKey("ndr_events.id"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    outcome_id: Mapped[int | None] = mapped_column(ForeignKey("outcomes.id"))
    action: Mapped[Action]
    payload_encrypted: Mapped[str]
    status: Mapped[OutboxStatus] = mapped_column(server_default=OutboxStatus.PENDING.value)
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_error: Mapped[str | None]
    completed_at: Mapped[datetime | None]


class TimelineEvent(BigIntId, CreatedAt, Base):
    """Append-only: a trigger rejects UPDATE, DELETE and TRUNCATE."""

    __tablename__ = "timeline_events"
    __table_args__ = (
        Index(None, "shipment_id", "id"),
        # One reminder per conversation, ever.
        Index(
            "uq_timeline_events_one_reminder",
            "conversation_id",
            unique=True,
            postgresql_where=text("type = 'reminder_sent'"),
        ),
    )

    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversations.id"))
    type: Mapped[TimelineEventType]
    data: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'"))


class LlmCall(BigIntId, CreatedAt, Base):
    __tablename__ = "llm_calls"
    __table_args__ = (
        Index(None, "conversation_id"),
        Index(None, "created_at"),
        Index(None, "request_id"),
    )

    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversations.id"))
    # All attempts of one request share it; attempt counts from 1.
    request_id: Mapped[uuid.UUID]
    attempt: Mapped[int] = mapped_column(SmallInteger)
    provider: Mapped[str]
    model: Mapped[str]
    key_id: Mapped[str]  # a label for the key, never the key
    status: Mapped[str]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 8))
    latency_ms: Mapped[int]
