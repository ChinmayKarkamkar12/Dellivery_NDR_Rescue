"""Runs a conversation: one entry point for real chat, the console and the eval hooks alike.

A customer turn:
  lock the conversation -> store the message -> STOP and abuse screening (no LLM) -> read the
  message (rules, then the LLM on masked text) -> the policy engine picks the next step ->
  queue a confirmed write in the outbox, in the same transaction -> render templates -> output
  guard -> check opt-out and pause again -> send -> wait for the write (budgeted) -> say how
  it ended.
"""

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent import brands
from app.agent import language as languages
from app.agent.brand import BrandRules
from app.agent.brand_templates import render_for
from app.agent.extraction import Extraction, Extractor
from app.agent.intents import Intent
from app.agent.lock import ConversationLock
from app.agent.policy import (
    OPENING,
    Asked,
    Decision,
    Draft,
    Reply,
    Turn,
    bookable_days,
    decide,
)
from app.agent.states import transition
from app.agent.templates import (
    DEFAULT_LANGUAGE,
    Template,
    amount_label,
    day_label,
    days_label,
    slot_label,
)
from app.core.logging import get_logger
from app.core.security import PiiCipher
from app.db.enums import (
    Action,
    ConversationState,
    Direction,
    Language,
    OutboxStatus,
    Sender,
    TimelineEventType,
)
from app.db.models import Brand, Conversation, NdrEvent, Shipment
from app.db.repositories import (
    LlmCallRepository,
    MessageRepository,
    NdrRepository,
    OutboxRepository,
    OutcomeRepository,
    TimelineRepository,
    TmsAccountRepository,
)
from app.safety.pii import KnownPii, PiiVault, Vault, mask
from app.safety.screening import Screen, screen
from app.safety.service import SafetyService
from app.tms.commands import (
    Command,
    Reattempt,
    ReturnToOrigin,
    SwitchToPrepaid,
    UpdateAddress,
    idempotency_key,
)
from app.tms.dates import IST
from app.tms.errors import TmsError, TmsRejected
from app.tms.registry import TmsClients
from app.workers.outbox import OutboxProcessor

logger = get_logger(__name__)

# The bot has asked something and waits for the customer: silence here earns a reminder.
_AWAITING_CUSTOMER = frozenset(
    {ConversationState.OPENED, ConversationState.COLLECTING, ConversationState.CONFIRMING}
)

NO_LANDMARK = "-"
RTO_REASON = "Customer does not want the order (confirmed in chat)"
_DONE = {
    Action.REATTEMPT: Template.DONE_REATTEMPT,
    Action.ADDRESS_UPDATE: Template.DONE_ADDRESS,
    Action.PREPAID: Template.DONE_PREPAID,
    Action.RTO: Template.DONE_RTO,
}


class ConversationNotFound(LookupError):
    pass


class AwbNotFound(LookupError):
    pass


class TmsKeyRejected(Exception):
    pass


@dataclass
class Timings:
    """Milliseconds per stage, for the latency analysis. Write-back is kept apart."""

    started: float = field(default_factory=time.perf_counter)
    stages: dict[str, float] = field(default_factory=dict)
    _mark: float = field(default_factory=time.perf_counter)

    def lap(self, stage: str) -> None:
        now = time.perf_counter()
        self.stages[stage] = self.stages.get(stage, 0) + (now - self._mark) * 1000
        self._mark = now

    def total_ms(self) -> int:
        return round((time.perf_counter() - self.started) * 1000)


@dataclass
class _Context:
    conversation: Conversation
    shipment: Shipment
    ndr: NdrEvent
    brand: str
    rules: BrandRules
    known: KnownPii
    city: str

    @property
    def language(self) -> Language:
        return self.rules.language(self.conversation.language or DEFAULT_LANGUAGE)


@dataclass(frozen=True)
class OrchestratorConfig:
    write_back_budget_s: float = 20.0  # the eval hook allows 25 s for the whole reply
    pincode_check_s: float = 4.0
    # Reading the NDR when a conversation starts. When the key's 30-a-minute budget is full,
    # waiting for a slot beats failing the start; 25 s, like the reply hook's budget.
    start_lookup_s: float = 25.0
    # A silent customer gets one reminder after this, then becomes NO_RESPONSE after it again.
    reminder_delay_s: float = 7200.0


class Orchestrator:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        redis: Redis,
        cipher: PiiCipher,
        extractor: Extractor,
        clients: TmsClients,
        outbox: OutboxProcessor,
        config: OrchestratorConfig | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sessions = sessions
        self._cipher = cipher
        self._extractor = extractor
        self._clients = clients
        self._outbox = outbox
        self._vaults = PiiVault(redis, cipher)
        self._lock = ConversationLock(redis)
        self._config = config or OrchestratorConfig()
        self._now = now

    # Starting

    async def start_for_awb(
        self, awb: str, api_key: str, language: Language | None = None
    ) -> tuple[uuid.UUID, list[str]]:
        """Read the AWB's NDR from the TMS with this key, store it, and send the opener.
        `language` overrides the customer's preferred one for the opener (demo chats)."""
        # A new key is saved only after the TMS has accepted it and returned this AWB's NDR,
        # so requests with made-up keys leave nothing in the database.
        async with self._sessions() as session:
            account = await TmsAccountRepository(session, self._cipher).find(api_key)
        client = self._clients.for_key(api_key, account)
        try:
            events = await client.ndrs_for(awb, deadline_s=self._config.start_lookup_s)
        except TmsRejected as error:
            if error.status in (401, 403):
                raise TmsKeyRejected from None
            if error.status == 404:
                raise AwbNotFound(awb) from None
            raise
        events = [event for event in events if event.awb == awb]
        if not events:
            raise AwbNotFound(awb)
        event = max(events, key=lambda e: e.attempt_no)
        async with self._sessions.begin() as session:
            account = await TmsAccountRepository(session, self._cipher).get_or_create(
                api_key, label="Eval"
            )
            await NdrRepository(session, self._cipher).ingest(account, [event])
            conversation_id = await session.scalar(
                select(Conversation.id)
                .join(Shipment, Shipment.id == Conversation.shipment_id)
                .join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
                .where(
                    Shipment.tms_account_id == account,
                    Shipment.awb == awb,
                    NdrEvent.attempt_no == event.attempt_no,
                )
            )
        if conversation_id is None:
            raise AwbNotFound(awb)
        return conversation_id, await self.open(conversation_id, language)

    async def open(self, conversation_id: uuid.UUID, language: Language | None = None) -> list[str]:
        """Send the first message. Repeating it returns the last message instead of a new one."""
        async with self._lock.hold(conversation_id), self._sessions.begin() as session:
            ctx = await self._load(session, conversation_id)
            conversation = ctx.conversation
            safety = SafetyService(session, self._cipher)
            if conversation.state is not ConversationState.NEW:
                last = await MessageRepository(session, self._cipher).last_outbound(conversation_id)
                return [last] if last else []
            timeline = TimelineRepository(session)
            if conversation.bot_paused:
                return []
            if await safety.is_opted_out(conversation_id):
                conversation.state = transition(conversation.state, ConversationState.OPTED_OUT)
                await timeline.append(
                    ctx.shipment.id,
                    TimelineEventType.OPTED_OUT,
                    {"by": "earlier_opt_out"},
                    conversation_id,
                )
                return []
            conversation.language = language or ctx.shipment.preferred_language or DEFAULT_LANGUAGE
            conversation.state = transition(conversation.state, ConversationState.OPENED)
            conversation.last_activity_at = self._now()
            template, asked = OPENING[ctx.ndr.reason_code]
            draft = Draft(asked=asked)
            conversation.draft_encrypted = self._cipher.encrypt(draft.to_json())
            text = self._render(Reply(template), ctx, draft)
            return await self._send(session, ctx, [text], latency_ms=None)

    # A customer message

    async def handle(self, conversation_id: uuid.UUID, text: str) -> list[str]:
        timings = Timings()
        async with self._lock.hold(conversation_id):
            timings.lap("lock")
            replies, write = await self._turn(conversation_id, text, timings)
            turn_ms = timings.total_ms()
            if write is Action.OPT_OUT:
                # Already confirmed to the customer; let the TMS hear it before we answer.
                await self._outbox.drain(conversation_id, self._config.write_back_budget_s)
                timings.lap("write_back")
            elif write is not None:
                replies = await self._after_write(conversation_id, write, timings)
        logger.info(
            "turn_done",
            conversation_id=str(conversation_id),
            turn_ms=turn_ms,
            total_ms=timings.total_ms(),
            **{f"{stage}_ms": round(ms) for stage, ms in timings.stages.items()},
        )
        return replies

    async def _turn(
        self, conversation_id: uuid.UUID, text: str, timings: Timings
    ) -> tuple[list[str], Action | None]:
        async with self._sessions.begin() as session:
            ctx = await self._load(session, conversation_id)
            conversation = ctx.conversation
            vault = await self._vaults.load(conversation_id)
            detected = languages.detect(text)
            if detected is not None:
                conversation.language = detected
            conversation.last_activity_at = self._now()
            conversation.reminder_due_at = None  # they answered; our reply sets the next one
            message_id = await MessageRepository(session, self._cipher).add(
                conversation_id,
                Direction.IN,
                Sender.CUSTOMER,
                text,
                mask(text, ctx.known, vault),
                detected,
            )
            await TimelineRepository(session).append(
                ctx.shipment.id,
                TimelineEventType.MESSAGE_IN,
                {"message_id": message_id, "sender": Sender.CUSTOMER.value,
                 "language": detected.value if detected else None},
                conversation_id,
            )  # fmt: skip

            # Safety checks that never wait for an LLM.
            safety = SafetyService(session, self._cipher)
            screened = screen(text)
            timings.lap("safety")
            if screened is Screen.OPT_OUT:
                closing = await safety.opt_out(conversation_id)
                await self._vaults.save(conversation_id, vault)
                sent = await self._send_final(session, ctx, closing)
                return sent, (Action.OPT_OUT if closing is not None else None)
            if conversation.bot_paused:
                # A person has this conversation: store the message and do nothing else. Only
                # STOP, above, still acts; the bot neither reads, decides nor writes.
                if screened is Screen.ABUSE:
                    conversation.needs_human = True
                await self._vaults.save(conversation_id, vault)
                return [], None
            if screened is Screen.ABUSE:
                closing = await safety.close_for_abuse(conversation_id)
                await self._vaults.save(conversation_id, vault)
                return await self._send_final(session, ctx, closing), None

            draft = Draft.from_json(
                self._cipher.decrypt(conversation.draft_encrypted)
                if conversation.draft_encrypted
                else None
            )
            today = self._now().astimezone(IST).date()
            reading = await self._read(ctx, text, today, vault, timings, session)
            if reading.intent is Intent.OPT_OUT:
                # Worded in a way the keyword list doesn't know.
                closing = await safety.opt_out(conversation_id)
                await self._vaults.save(conversation_id, vault)
                sent = await self._send_final(session, ctx, closing)
                return sent, (Action.OPT_OUT if closing is not None else None)
            serviceable = await self._check_pincode(ctx, reading, timings)

            decision = decide(
                Turn(
                    state=conversation.state,
                    reason=ctx.ndr.reason_code,
                    draft=draft,
                    reading=reading,
                    text=text,
                    today=today,
                    pincode_serviceable=serviceable,
                    city=ctx.city,
                    allowed=ctx.rules.allowed,
                    max_days=ctx.rules.max_days,
                )
            )
            decision, write = await self._apply(session, ctx, decision)
            timings.lap("policy")
            texts: list[str] = []
            if write is None:
                rendered = [
                    self._render(reply, ctx, decision.draft, decision.rejected_pincode)
                    for reply in decision.replies
                ]
                texts = await self._send(
                    session,
                    ctx,
                    rendered,
                    latency_ms=timings.total_ms(),
                    handoff=decision.state is ConversationState.ESCALATED,
                )
            await self._vaults.save(conversation_id, vault)
            timings.lap("send")
            return texts, write

    async def _read(
        self,
        ctx: _Context,
        text: str,
        today: date,
        vault: Vault,
        timings: Timings,
        session: AsyncSession,
    ) -> Extraction:
        reading = await self._extractor.extract(
            text,
            reason=ctx.ndr.reason_code,
            today=today,
            conversation_id=ctx.conversation.id,
            known=ctx.known,
            vault=vault,
        )
        timings.lap("llm" if reading.completion is not None else "rules")
        if reading.completion is not None:
            await LlmCallRepository(session).add(reading.completion.calls)
        if reading.abusive:
            # The lexicon missed it; a person decides, rather than closing on a model's guess.
            ctx.conversation.needs_human = True
        await TimelineRepository(session).append(
            ctx.shipment.id,
            TimelineEventType.LLM_DECISION,
            {
                "intent": reading.intent.value,
                "source": reading.source,
                "day_offset": reading.day_offset,
                "slot": reading.slot.value if reading.slot else None,
                "abusive": reading.abusive,
            },
            ctx.conversation.id,
        )
        return reading

    async def _check_pincode(
        self, ctx: _Context, reading: Extraction, timings: Timings
    ) -> bool | None:
        pincode = reading.pincode
        if pincode is None or len(pincode) != 6 or pincode.startswith("0"):
            return None
        try:
            client = await self._clients.for_account(ctx.shipment.tms_account_id)
            serviceable = await client.is_serviceable(
                pincode, deadline_s=self._config.pincode_check_s
            )
        except TmsError as error:
            # Unknown: accept it; the address write itself will refuse a bad one.
            logger.warning("pincode_check_failed", error=type(error).__name__)
            serviceable = None
        timings.lap("tms_read")
        return serviceable

    async def _apply(
        self, session: AsyncSession, ctx: _Context, decision: Decision
    ) -> tuple[Decision, Action | None]:
        """Store the decision. A confirmed write is queued in this same transaction."""
        conversation = ctx.conversation
        timeline = TimelineRepository(session)
        draft = decision.draft
        if decision.needs_human:
            conversation.needs_human = True
        if "proposed" in decision.notes and draft.action is not None:
            await timeline.append(
                ctx.shipment.id,
                TimelineEventType.OUTCOME_PROPOSED,
                {"action": draft.action.value},
                conversation.id,
            )
        write = decision.write
        state = decision.state
        if write is not None:
            queued = await self._queue(session, ctx, draft)
            if not queued:
                # A re-attempt is already booked for this NDR: never book a second one.
                state = ConversationState.ESCALATED
                conversation.needs_human = True
                write = None
                decision = Decision(state, draft, (Reply(Template.HANDOFF),), needs_human=True)
        if state is not conversation.state:
            conversation.state = transition(conversation.state, state)
            if state is ConversationState.ESCALATED:
                await timeline.append(
                    ctx.shipment.id,
                    TimelineEventType.CLOSED,
                    {"reason": "handoff", "why": list(decision.notes) or ["write_conflict"]},
                    conversation.id,
                )
        conversation.draft_encrypted = self._cipher.encrypt(draft.to_json())
        return decision, write

    async def _queue(self, session: AsyncSession, ctx: _Context, draft: Draft) -> bool:
        command = self._command(ctx, draft)
        conversation = ctx.conversation
        outcome_id = await OutcomeRepository(session, self._cipher).add_confirmed(
            conversation.id, command.action, command.body(), self._now()
        )
        try:
            async with session.begin_nested():
                await OutboxRepository(session, self._cipher).enqueue(
                    idempotency_key=idempotency_key(
                        ctx.shipment.tms_account_id, ctx.shipment.awb, ctx.ndr.attempt_no, command
                    ),
                    ndr_event_id=ctx.ndr.id,
                    conversation_id=conversation.id,
                    action=command.action,
                    payload=command.body(),
                    outcome_id=outcome_id,
                )
        except IntegrityError:
            logger.warning("second_reattempt_refused", conversation_id=str(conversation.id))
            return False
        await TimelineRepository(session).append(
            ctx.shipment.id,
            TimelineEventType.OUTCOME_CONFIRMED,
            {"action": command.action.value, "queued": True},
            conversation.id,
        )
        return True

    def _command(self, ctx: _Context, draft: Draft) -> Command:
        match draft.action:
            case Action.REATTEMPT if draft.day is not None and draft.slot is not None:
                return Reattempt(date=draft.day, slot=draft.slot)
            case Action.ADDRESS_UPDATE if draft.line1 and draft.pincode:
                return UpdateAddress(
                    line1=draft.line1,
                    landmark=draft.landmark or NO_LANDMARK,
                    city=ctx.city,
                    pincode=draft.pincode,
                )
            case Action.PREPAID:
                return SwitchToPrepaid()
            case Action.RTO:
                return ReturnToOrigin(reason=RTO_REASON)
        raise ValueError(f"incomplete draft for {draft.action}")

    async def _after_write(
        self, conversation_id: uuid.UUID, action: Action, timings: Timings
    ) -> list[str]:
        """Wait for the write, within budget, then tell the customer how it ended."""
        await self._outbox.drain(conversation_id, self._config.write_back_budget_s)
        timings.lap("write_back")
        async with self._sessions.begin() as session:
            ctx = await self._load(session, conversation_id)
            draft = Draft.from_json(
                self._cipher.decrypt(ctx.conversation.draft_encrypted)
                if ctx.conversation.draft_encrypted
                else None
            )
            handoff = False
            match ctx.conversation.state:
                case ConversationState.RESOLVED | ConversationState.RTO_CONFIRMED:
                    template = _DONE[action]
                case ConversationState.ESCALATED:
                    skipped = (
                        await OutboxRepository(session, self._cipher).last_status(conversation_id)
                        is OutboxStatus.CANCELLED
                    )
                    template = Template.WRITE_SKIPPED if skipped else Template.WRITE_FAILED
                    handoff = True  # escalated now, but the customer must still be told
                case _:
                    # Still going: never claim it is done.
                    template = Template.WRITE_PENDING
            text = self._render(Reply(template), ctx, draft)
            return await self._send(
                session, ctx, [text], latency_ms=timings.total_ms(), handoff=handoff
            )

    # Sending

    async def _send(
        self,
        session: AsyncSession,
        ctx: _Context,
        texts: list[str],
        latency_ms: int | None,
        handoff: bool = False,
    ) -> list[str]:
        """Guard every text, check opt-out and pause right before sending, then store.
        `handoff`: this turn hands over to a human, so its message still goes out."""
        safety = SafetyService(session, self._cipher)
        messages = MessageRepository(session, self._cipher)
        sent: list[str] = []
        for text in texts:
            guarded = await safety.guard_outbound(ctx.conversation.id, text, ctx.language)
            if not await safety.may_send(ctx.conversation.id, Sender.BOT, handoff=handoff):
                logger.info("send_blocked", conversation_id=str(ctx.conversation.id))
                break
            await self._store_out(session, messages, ctx, guarded, latency_ms)
            sent.append(guarded)
        if sent:
            self._schedule_reminder(ctx.conversation, ctx.rules)
        return sent

    def _schedule_reminder(self, conversation: Conversation, rules: BrandRules) -> None:
        """After the bot's message: if it waits for the customer, remind them once later."""
        if conversation.state in _AWAITING_CUSTOMER:
            delay = timedelta(seconds=rules.reminder_delay_s or self._config.reminder_delay_s)
            conversation.reminder_due_at = self._now() + delay
        else:
            conversation.reminder_due_at = None

    async def _send_final(
        self, session: AsyncSession, ctx: _Context, text: str | None
    ) -> list[str]:
        """The opt-out or abuse confirmation: the last message by design, so no may_send."""
        if text is None:
            return []
        safety = SafetyService(session, self._cipher)
        guarded = await safety.guard_outbound(ctx.conversation.id, text, ctx.language)
        await self._store_out(session, MessageRepository(session, self._cipher), ctx, guarded, None)
        ctx.conversation.reminder_due_at = None
        return [guarded]

    async def _store_out(
        self,
        session: AsyncSession,
        messages: MessageRepository,
        ctx: _Context,
        text: str,
        latency_ms: int | None,
        kind: str | None = None,
    ) -> None:
        message_id = await messages.add(
            ctx.conversation.id,
            Direction.OUT,
            Sender.BOT,
            text,
            mask(text, ctx.known, Vault()),
            ctx.language,
            latency_ms,
        )
        data: dict[str, Any] = {
            "message_id": message_id,
            "sender": Sender.BOT.value,
            "language": ctx.language.value,
        }
        if kind is not None:
            data["kind"] = kind
        await TimelineRepository(session).append(
            ctx.shipment.id, TimelineEventType.MESSAGE_OUT, data, ctx.conversation.id
        )

    # Silence

    async def remind(self, conversation_id: uuid.UUID) -> str | None:
        """Called by the reminder sweep when `reminder_due_at` has passed. The first time, send
        the one reminder; the next time, mark the conversation NO_RESPONSE for a person.
        Returns what it did ("reminded", "no_response") or None if nothing was due."""
        async with self._lock.hold(conversation_id), self._sessions.begin() as session:
            ctx = await self._load(session, conversation_id)  # locks the row
            conversation = ctx.conversation
            now = self._now()
            due = conversation.reminder_due_at
            if (
                due is None
                or due > now
                or conversation.state not in _AWAITING_CUSTOMER
                or conversation.bot_paused
            ):
                return None
            timeline = TimelineRepository(session)
            if conversation.reminder_sent_at is None:
                draft = Draft.from_json(
                    self._cipher.decrypt(conversation.draft_encrypted)
                    if conversation.draft_encrypted
                    else None
                )
                text = self._render(Reply(Template.REMINDER), ctx, draft)
                safety = SafetyService(session, self._cipher)
                guarded = await safety.guard_outbound(conversation_id, text, ctx.language)
                if not await safety.may_send(conversation_id, Sender.BOT):
                    conversation.reminder_due_at = None
                    return None
                await self._store_out(
                    session, MessageRepository(session, self._cipher), ctx, guarded, None,
                    kind="reminder",
                )  # fmt: skip
                conversation.reminder_sent_at = now
                # The unique index makes a second one fail, whatever happens above.
                await timeline.append(
                    ctx.shipment.id, TimelineEventType.REMINDER_SENT, {}, conversation_id
                )
                self._schedule_reminder(conversation, ctx.rules)  # the second silent window
                logger.info("reminder_sent", conversation_id=str(conversation_id))
                return "reminded"
            conversation.state = transition(conversation.state, ConversationState.NO_RESPONSE)
            conversation.needs_human = True
            conversation.reminder_due_at = None
            await timeline.append(
                ctx.shipment.id,
                TimelineEventType.CLOSED,
                {"reason": "no_response"},
                conversation_id,
            )
            logger.info("no_response", conversation_id=str(conversation_id))
            return "no_response"

    def _render(
        self, reply: Reply, ctx: _Context, draft: Draft, rejected_pincode: str | None = None
    ) -> str:
        today = self._now().astimezone(IST).date()
        language = ctx.language
        params: dict[str, str] = {
            "brand": ctx.brand,
            "amount": amount_label(ctx.shipment.cod_amount_paise),
            "days": days_label(bookable_days(today, ctx.rules.max_days), today, language),
            "day": day_label(draft.day, today, language) if draft.day else "",
            "slot": slot_label(draft.slot, language) if draft.slot else "",
            "line1": draft.line1 or "",
            "landmark": draft.landmark or NO_LANDMARK,
            "pincode": rejected_pincode or draft.pincode or "",
            "city": ctx.city,
        }
        return render_for(reply.template, language, ctx.rules, **params)

    # Loading

    async def _load(self, session: AsyncSession, conversation_id: uuid.UUID) -> _Context:
        row = (
            await session.execute(
                select(Conversation, Shipment, NdrEvent, Brand)
                .join(Shipment, Shipment.id == Conversation.shipment_id)
                .join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
                .join(Brand, Brand.id == Shipment.brand_id)
                .where(Conversation.id == conversation_id)
                .with_for_update(of=Conversation)
            )
        ).first()
        if row is None:
            raise ConversationNotFound(str(conversation_id))
        conversation, shipment, ndr, brand = row
        address: dict[str, Any] = json.loads(self._cipher.decrypt(shipment.address_encrypted))
        parts = tuple(str(address[key]) for key in ("line1", "landmark") if address.get(key))
        known = KnownPii(
            name=self._cipher.decrypt(shipment.customer_name_encrypted),
            phone=self._cipher.decrypt(shipment.phone_encrypted),
            address_parts=parts,
        )
        rules = brands.rules_of(brand)
        name = rules.display_name or brand.name
        return _Context(conversation, shipment, ndr, name, rules, known, shipment.city)


__all__ = [
    "Asked",
    "AwbNotFound",
    "ConversationNotFound",
    "Orchestrator",
    "OrchestratorConfig",
    "TmsKeyRejected",
]
