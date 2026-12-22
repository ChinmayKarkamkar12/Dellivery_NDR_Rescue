"""Safety actions that touch the database. The agent calls these; it never bypasses them.

- `may_send` runs immediately before every outbound message, reminders included.
- `opt_out` and `close_for_abuse` return the one message to send, or None if that message was
  already sent. Send it without asking `may_send`: it is the last message by design.
- `guard_outbound` runs on every outbound text and swaps a blocked one for a safe template.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.states import can_transition, transition
from app.agent.templates import Template, render
from app.core.logging import get_logger
from app.core.security import PiiCipher
from app.db.enums import ConversationState, Language, Sender, TimelineEventType
from app.db.models import Conversation, NdrEvent, Shipment
from app.db.repositories import OptOutRepository, OutboxRepository, TimelineRepository
from app.safety import guard
from app.tms.commands import OptOutCustomer, idempotency_key

log = get_logger(__name__)

# The bot stays quiet in these; a human may still write in a closed or escalated one.
_BOT_SILENT = {ConversationState.CLOSED_ABUSE, ConversationState.ESCALATED}


@dataclass(frozen=True)
class _Loaded:
    conversation: Conversation
    shipment: Shipment
    ndr: NdrEvent


class SafetyService:
    def __init__(self, session: AsyncSession, cipher: PiiCipher) -> None:
        self._session = session
        self._cipher = cipher
        self._opt_outs = OptOutRepository(session, cipher)
        self._timeline = TimelineRepository(session)

    async def _load(self, conversation_id: uuid.UUID, lock: bool = False) -> _Loaded:
        query = (
            select(Conversation, Shipment, NdrEvent)
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
            .where(Conversation.id == conversation_id)
        )
        if lock:
            query = query.with_for_update(of=Conversation)
        conversation, shipment, ndr = (await self._session.execute(query)).one()
        return _Loaded(conversation, shipment, ndr)

    async def is_opted_out(self, conversation_id: uuid.UUID) -> bool:
        loaded = await self._load(conversation_id)
        if loaded.conversation.state is ConversationState.OPTED_OUT:
            return True
        # By phone, so an opt-out also covers this customer's other parcels.
        return await self._opt_outs.is_hash_opted_out(
            loaded.shipment.tms_account_id, loaded.shipment.phone_hash
        )

    async def may_send(self, conversation_id: uuid.UUID, sender: Sender) -> bool:
        if await self.is_opted_out(conversation_id):
            return False
        if sender is Sender.BOT:
            conversation = (await self._load(conversation_id)).conversation
            return not conversation.bot_paused and conversation.state not in _BOT_SILENT
        return True

    async def opt_out(self, conversation_id: uuid.UUID) -> str | None:
        """Record the opt-out here and in the TMS, cancel reminders, return the confirmation."""
        loaded = await self._load(conversation_id, lock=True)
        conversation, shipment = loaded.conversation, loaded.shipment
        if conversation.state is ConversationState.OPTED_OUT:
            return None  # confirmed once already: send nothing more
        conversation.state = transition(conversation.state, ConversationState.OPTED_OUT)
        conversation.reminder_due_at = None
        await self._opt_outs.add_hash(shipment.tms_account_id, shipment.phone_hash)
        command = OptOutCustomer()
        await OutboxRepository(self._session, self._cipher).enqueue(
            idempotency_key=idempotency_key(shipment.awb, loaded.ndr.attempt_no, command),
            ndr_event_id=loaded.ndr.id,
            conversation_id=conversation.id,
            action=command.action,
            payload=command.body(),
        )
        await self._timeline.append(
            shipment.id, TimelineEventType.OPTED_OUT, {"by": "customer"}, conversation.id
        )
        return render(Template.OPT_OUT_CONFIRMED, conversation.language)

    async def close_for_abuse(self, conversation_id: uuid.UUID) -> str | None:
        """Close politely on the first abusive message and hand it to a human. No TMS write."""
        loaded = await self._load(conversation_id, lock=True)
        conversation = loaded.conversation
        if not can_transition(conversation.state, ConversationState.CLOSED_ABUSE):
            # Already closed, opted out or finished: nothing more to say.
            log.info("abuse_after_close", conversation_id=str(conversation.id))
            return None
        conversation.state = transition(conversation.state, ConversationState.CLOSED_ABUSE)
        conversation.needs_human = True
        conversation.reminder_due_at = None
        await self._timeline.append(
            loaded.shipment.id, TimelineEventType.CLOSED, {"reason": "abuse"}, conversation.id
        )
        return render(Template.ABUSE_CLOSE, conversation.language)

    async def guard_outbound(
        self, conversation_id: uuid.UUID, text: str, language: Language | None
    ) -> str:
        result = guard.check(text)
        if result.allowed:
            return text
        loaded = await self._load(conversation_id)
        promises = sorted(promise.value for promise in result.promises)
        # The timeline holds no message text, only what kind of promise was stopped.
        await self._timeline.append(
            loaded.shipment.id,
            TimelineEventType.GUARD_BLOCKED,
            {"promises": promises, "replaced_with": Template.SAFE_FALLBACK.value},
            conversation_id,
        )
        log.warning("guard_blocked", conversation_id=str(conversation_id), promises=promises)
        return render(Template.SAFE_FALLBACK, language)
