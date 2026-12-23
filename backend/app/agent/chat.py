"""The customer chat page's view of a conversation, and demo chats on the TMS sandbox.

A chat is opened only through a signed link (`ChatLinks`), never by AWB. Messages go through
the same orchestrator as every other channel.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent import brands
from app.agent.orchestrator import ConversationNotFound, Orchestrator
from app.agent.policy import Draft
from app.agent.quick_replies import QuickReply, quick_replies
from app.agent.templates import DEFAULT_LANGUAGE, day_label, slot_label
from app.core.security import PiiCipher
from app.db.enums import ConversationState, Language, ReasonCode
from app.db.models import Brand, Conversation, NdrEvent, Shipment
from app.db.repositories import MessageRepository, StoredMessage
from app.tms.dates import IST
from app.tms.registry import TmsClients

# The chat has ended: the composer is closed.
ENDED = frozenset({ConversationState.OPTED_OUT, ConversationState.CLOSED_ABUSE})


@dataclass(frozen=True)
class ConfirmCard:
    """The outcome the bot read back, for a card with one Confirm button."""

    action: str
    day: str | None
    slot: str | None
    line1: str | None
    landmark: str | None
    pincode: str | None


@dataclass(frozen=True)
class ChatView:
    conversation_id: uuid.UUID
    awb: str
    brand: str
    language: Language
    state: ConversationState
    ended: bool
    messages: list[StoredMessage]
    quick_replies: list[QuickReply]
    confirm: ConfirmCard | None


class DemoUnavailable(Exception):
    """Demo chats are off, or the server has no TMS key."""


class ChatService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        cipher: PiiCipher,
        orchestrator: Orchestrator,
        clients: TmsClients,
        demo_api_key: str | None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sessions = sessions
        self._cipher = cipher
        self._orchestrator = orchestrator
        self._clients = clients
        self._demo_key = demo_api_key
        self._now = now

    async def view(
        self, conversation_id: uuid.UUID, after: int = 0, language: Language | None = None
    ) -> ChatView:
        """Messages after `after`, and chips in `language` (default: the conversation's)."""
        async with self._sessions() as session:
            row = (
                await session.execute(
                    select(Conversation, Shipment.awb, Brand, NdrEvent.reason_code)
                    .join(Shipment, Shipment.id == Conversation.shipment_id)
                    .join(Brand, Brand.id == Shipment.brand_id)
                    .join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
                    .where(Conversation.id == conversation_id)
                )
            ).first()
            if row is None:
                raise ConversationNotFound(str(conversation_id))
            conversation, awb, brand, reason = row
            messages = await MessageRepository(session, self._cipher).since(conversation_id, after)
        draft = Draft.from_json(
            self._cipher.decrypt(conversation.draft_encrypted)
            if conversation.draft_encrypted
            else None
        )
        rules = brands.rules_of(brand)
        shown = rules.language(language or conversation.language or DEFAULT_LANGUAGE)
        today = self._now().astimezone(IST).date()
        state = conversation.state
        # While a person is replying, a chip or a Confirm button would reach nobody.
        paused = conversation.bot_paused
        return ChatView(
            conversation_id=conversation_id,
            awb=awb,
            brand=rules.display_name or brand.name,
            language=conversation.language or DEFAULT_LANGUAGE,
            state=state,
            ended=state in ENDED,
            messages=messages,
            quick_replies=[]
            if paused
            else quick_replies(state, reason, draft, shown, today, rules),
            confirm=None if paused else self._card(state, draft, shown, today),
        )

    @staticmethod
    def _card(
        state: ConversationState, draft: Draft, language: Language, today: date
    ) -> ConfirmCard | None:
        if state is not ConversationState.CONFIRMING or draft.action is None:
            return None
        return ConfirmCard(
            action=draft.action.value,
            day=day_label(draft.day, today, language) if draft.day else None,
            slot=slot_label(draft.slot, language) if draft.slot else None,
            line1=draft.line1,
            landmark=draft.landmark,
            pincode=draft.pincode,
        )

    async def send(self, conversation_id: uuid.UUID, text: str) -> None:
        await self._orchestrator.handle(conversation_id, text)

    async def start_demo(self, reason: ReasonCode, language: Language) -> uuid.UUID:
        """A fresh NDR on the TMS sandbox, and its conversation, opened."""
        if self._demo_key is None:
            raise DemoUnavailable
        created = await self._clients.for_key(self._demo_key).create_sandbox_ndr(
            reason, language, "Demo Customer"
        )
        awb = str(created["awb"])
        conversation_id, _ = await self._orchestrator.start_for_awb(awb, self._demo_key, language)
        return conversation_id
