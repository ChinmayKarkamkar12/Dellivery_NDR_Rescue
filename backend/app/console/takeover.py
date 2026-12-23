"""A person taking over a conversation, replying, and handing it back.

No race with the bot: a turn holds the conversation row (`FOR UPDATE`) while it decides and
sends, and takeover needs the same row. So takeover waits for a turn in progress, and once it
has returned, every later send sees `bot_paused` and stays quiet.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.orchestrator import ConversationNotFound
from app.agent.templates import DEFAULT_LANGUAGE
from app.core.logging import get_logger
from app.core.security import PiiCipher
from app.db.enums import ConversationState, Direction, Sender, TimelineEventType
from app.db.models import Conversation, Shipment
from app.db.repositories import MessageRepository, TimelineRepository
from app.safety import guard
from app.safety.pii import KnownPii, Vault, mask
from app.safety.service import SafetyService

logger = get_logger(__name__)

_AWAITING_CUSTOMER = frozenset(
    {ConversationState.OPENED, ConversationState.COLLECTING, ConversationState.CONFIRMING}
)


class NotTakenOver(Exception):
    """A reply needs the conversation to be taken over first, so the bot can't talk over it."""


class OptedOut(Exception):
    """The customer said STOP: nobody may message them."""


class PromiseBlocked(Exception):
    """The reply promises something nobody may promise. It was not sent."""

    def __init__(self, promises: list[str]) -> None:
        super().__init__(", ".join(promises))
        self.promises = promises


class TakeoverService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        cipher: PiiCipher,
        reminder_delay_s: float,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sessions = sessions
        self._cipher = cipher
        self._reminder_delay = timedelta(seconds=reminder_delay_s)
        self._now = now

    async def take_over(self, conversation_id: uuid.UUID, by: str) -> None:
        async with self._sessions.begin() as session:
            conversation = await self._locked(session, conversation_id)
            if conversation.bot_paused and conversation.assigned_to == by:
                return
            conversation.bot_paused = True
            conversation.assigned_to = by
            conversation.reminder_due_at = None
            await TimelineRepository(session).append(
                conversation.shipment_id,
                TimelineEventType.TAKEOVER_STARTED,
                {"by": by},
                conversation_id,
            )
        logger.info("takeover_started", conversation_id=str(conversation_id))

    async def hand_back(self, conversation_id: uuid.UUID, by: str) -> None:
        async with self._sessions.begin() as session:
            conversation = await self._locked(session, conversation_id)
            if not conversation.bot_paused:
                return
            conversation.bot_paused = False
            conversation.assigned_to = None
            if conversation.state in _AWAITING_CUSTOMER:
                # The bot carries on, so a person is no longer needed.
                conversation.needs_human = False
                conversation.reminder_due_at = self._now() + self._reminder_delay
            await TimelineRepository(session).append(
                conversation.shipment_id,
                TimelineEventType.TAKEOVER_ENDED,
                {"by": by},
                conversation_id,
            )
        logger.info("takeover_ended", conversation_id=str(conversation_id))

    async def reply(self, conversation_id: uuid.UUID, text: str) -> None:
        """Send a person's message. It passes the same output guard as the bot's."""
        blocked: list[str] = []
        async with self._sessions.begin() as session:
            conversation = await self._locked(session, conversation_id)
            if not conversation.bot_paused:
                raise NotTakenOver
            safety = SafetyService(session, self._cipher)
            if not await safety.may_send(conversation_id, Sender.HUMAN):
                raise OptedOut
            result = guard.check(text)
            timeline = TimelineRepository(session)
            if not result.allowed:
                # Refused, not rewritten: the person should know it did not go out.
                blocked = sorted(promise.value for promise in result.promises)
                await timeline.append(
                    conversation.shipment_id,
                    TimelineEventType.GUARD_BLOCKED,
                    {"promises": blocked, "sender": Sender.HUMAN.value},
                    conversation_id,
                )
            else:
                shipment = await session.get_one(Shipment, conversation.shipment_id)
                known = KnownPii(
                    name=self._cipher.decrypt(shipment.customer_name_encrypted),
                    phone=self._cipher.decrypt(shipment.phone_encrypted),
                )
                language = conversation.language or DEFAULT_LANGUAGE
                message_id = await MessageRepository(session, self._cipher).add(
                    conversation_id,
                    Direction.OUT,
                    Sender.HUMAN,
                    text,
                    mask(text, known, Vault()),
                    language,
                )
                conversation.last_activity_at = self._now()
                await timeline.append(
                    conversation.shipment_id,
                    TimelineEventType.MESSAGE_OUT,
                    {"message_id": message_id, "sender": Sender.HUMAN.value},
                    conversation_id,
                )
        if blocked:  # outside the transaction, so the timeline entry is kept
            raise PromiseBlocked(blocked)

    @staticmethod
    async def _locked(session: AsyncSession, conversation_id: uuid.UUID) -> Conversation:
        conversation = await session.scalar(
            select(Conversation).where(Conversation.id == conversation_id).with_for_update()
        )
        if conversation is None:
            raise ConversationNotFound(str(conversation_id))
        return conversation
