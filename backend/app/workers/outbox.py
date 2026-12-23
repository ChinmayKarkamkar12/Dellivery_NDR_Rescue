"""Sends queued TMS writes, exactly once, and records how each one ended.

A row is claimed with a lease: `next_attempt_at` moves into the future while it is being sent.
If the process dies mid-write, the lease runs out, another process claims the row, and sends it
with maybe_sent=True, so the client reads the shipment back before writing again.

The background worker drains every due row. The chat turn drains only its own conversation, so
it can answer "done" when the write lands within its budget.

Before a row's first send, the shipment is read once: the TMS accepts a re-attempt even after
an RTO, so writing to a closed shipment (returned, delivered) or booking over a re-attempt that
someone else already booked is refused here. Such a row is cancelled and a person takes over.
"""

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.states import can_transition
from app.core.logging import get_logger
from app.core.security import PiiCipher
from app.db.enums import Action, ConversationState, OutboxStatus, TimelineEventType
from app.db.models import Conversation, OutboxEntry, Shipment
from app.db.repositories import TimelineRepository
from app.tms.commands import (
    Command,
    OptOutCustomer,
    Reattempt,
    ReturnToOrigin,
    SwitchToPrepaid,
    UpdateAddress,
)
from app.tms.errors import (
    InvalidReattemptDate,
    TmsBusy,
    TmsError,
    TmsRejected,
    TmsUnavailable,
    TmsWriteUnconfirmed,
)
from app.tms.limiter import Priority
from app.tms.registry import TmsClients

logger = get_logger(__name__)

_COMMANDS: dict[Action, type[Command]] = {
    Action.REATTEMPT: Reattempt,
    Action.ADDRESS_UPDATE: UpdateAddress,
    Action.PREPAID: SwitchToPrepaid,
    Action.RTO: ReturnToOrigin,
    Action.OPT_OUT: OptOutCustomer,
}
# Statuses after which nothing about delivery can change. The sandbox shows RTO_CONFIRMED; the
# rest are what a production TMS would add.
_CLOSED = ("RTO", "DELIVERED", "CANCELLED", "LOST")
# Where a conversation goes when its write lands.
_DONE_STATE = {
    Action.REATTEMPT: ConversationState.RESOLVED,
    Action.ADDRESS_UPDATE: ConversationState.RESOLVED,
    Action.PREPAID: ConversationState.RESOLVED,
    Action.RTO: ConversationState.RTO_CONFIRMED,
}


def command_for(action: Action, payload: dict[str, Any]) -> Command:
    return _COMMANDS[action].model_validate(payload)


@dataclass(frozen=True)
class OutboxConfig:
    lease_s: float = 60  # longer than one write can take
    max_attempts: int = 6
    retry_base_s: float = 15
    write_deadline_s: float = 20
    idle_sleep_s: float = 1.0


@dataclass(frozen=True)
class _Claimed:
    id: int
    conversation_id: uuid.UUID
    action: Action
    payload: dict[str, Any]
    idempotency_key: str
    attempts: int
    maybe_sent: bool
    awb: str
    tms_account_id: int


class OutboxProcessor:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        cipher: PiiCipher,
        clients: TmsClients,
        config: OutboxConfig | None = None,
    ) -> None:
        # Leases and retries use the database clock, so every process agrees on what is due.
        self._sessions = sessions
        self._cipher = cipher
        self._clients = clients
        self._config = config or OutboxConfig()

    async def run(self) -> None:
        """Runs until cancelled."""
        while True:
            try:
                worked = await self.process_one()
            except (SQLAlchemyError, OSError) as error:
                logger.error("outbox_failed", error=type(error).__name__)
                worked = False
            if not worked:
                await asyncio.sleep(self._config.idle_sleep_s)

    async def drain(self, conversation_id: uuid.UUID, budget_s: float) -> bool:
        """Send this conversation's queued writes. True if none is left unfinished in time."""
        deadline = time.monotonic() + budget_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                return not await self._unfinished(conversation_id)
            if await self.process_one(conversation_id, deadline_s=remaining):
                continue
            if not await self._unfinished(conversation_id):
                return True
            # Another process holds it, or it waits for a retry: look again shortly.
            await asyncio.sleep(min(0.25, max(0.0, deadline - time.monotonic())))

    async def process_one(
        self, conversation_id: uuid.UUID | None = None, deadline_s: float | None = None
    ) -> bool:
        """Claim and send one due write. False if there was none."""
        claimed = await self._claim(conversation_id)
        if claimed is None:
            return False
        deadline = min(deadline_s or self._config.write_deadline_s, self._config.write_deadline_s)
        command = command_for(claimed.action, claimed.payload)
        try:
            client = await self._clients.for_account(claimed.tms_account_id)
            if not claimed.maybe_sent and claimed.action is not Action.OPT_OUT:
                if not await client.has_room_to_write():
                    await self._wait_for_slot(claimed)
                    return True
                shipment = await client.shipment(
                    claimed.awb, deadline_s=deadline, priority=Priority.WRITE
                )
                verdict = _precheck(claimed.action, shipment)
                if verdict == "already_applied":
                    await self._finish(claimed, verdict)
                    return True
                if verdict is not None:
                    await self._skip(claimed, verdict)
                    return True
            result = await client.write(
                claimed.awb,
                command,
                claimed.idempotency_key,
                maybe_sent=claimed.maybe_sent,
                deadline_s=deadline,
            )
        except TmsWriteUnconfirmed as error:
            await self._retry_later(claimed, error, maybe_sent=True)
        except TmsRejected as error:
            if claimed.action is Action.OPT_OUT and error.code == "OPTED_OUT":
                await self._finish(claimed, "already_opted_out")
            else:
                await self._give_up(claimed, f"rejected:{error.code or error.status}")
        except InvalidReattemptDate:
            await self._give_up(claimed, "date_passed")
        except TmsBusy:
            await self._wait_for_slot(claimed)
        except TmsUnavailable as error:
            await self._retry_later(claimed, error, maybe_sent=False)
        except (TmsError, LookupError) as error:
            await self._retry_later(claimed, error, maybe_sent=True)
        except asyncio.CancelledError:
            # The lease will run out and the next claim will read back first.
            logger.warning("outbox_write_cancelled", outbox_id=claimed.id)
            raise
        else:
            await self._finish(claimed, result.value)
        return True

    # Steps, each in its own transaction

    async def _claim(self, conversation_id: uuid.UUID | None) -> _Claimed | None:
        now = func.now()
        due = or_(
            and_(OutboxEntry.status == OutboxStatus.PENDING, OutboxEntry.next_attempt_at <= now),
            # A lease that ran out: its sender died or was cancelled mid-write.
            and_(
                OutboxEntry.status == OutboxStatus.IN_PROGRESS,
                OutboxEntry.next_attempt_at <= now,
            ),
        )
        query = (
            select(OutboxEntry, Shipment.awb, Shipment.tms_account_id)
            .join(Conversation, Conversation.id == OutboxEntry.conversation_id)
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .where(due)
            .order_by(OutboxEntry.id)
            .limit(1)
            .with_for_update(of=OutboxEntry, skip_locked=True)
        )
        if conversation_id is not None:
            query = query.where(OutboxEntry.conversation_id == conversation_id)
        async with self._sessions.begin() as session:
            row = (await session.execute(query)).first()
            if row is None:
                return None
            entry, awb, account_id = row
            maybe_sent = entry.status is OutboxStatus.IN_PROGRESS or entry.attempts > 0
            entry.status = OutboxStatus.IN_PROGRESS
            entry.attempts += 1
            entry.next_attempt_at = now + timedelta(seconds=self._config.lease_s)
            return _Claimed(
                id=entry.id,
                conversation_id=entry.conversation_id,
                action=entry.action,
                payload=json.loads(self._cipher.decrypt(entry.payload_encrypted)),
                idempotency_key=entry.idempotency_key,
                attempts=entry.attempts,
                maybe_sent=maybe_sent,
                awb=awb,
                tms_account_id=account_id,
            )

    async def _finish(self, claimed: _Claimed, result: str) -> None:
        async with self._sessions.begin() as session:
            entry = await session.get_one(OutboxEntry, claimed.id, with_for_update=True)
            entry.status = OutboxStatus.DONE
            entry.completed_at = func.now()
            entry.last_error = None
            conversation, shipment_id = await self._conversation(session, claimed)
            done = _DONE_STATE.get(claimed.action)
            writing = conversation.state is ConversationState.WRITING_BACK
            closing = done if writing else None
            if closing is not None:
                conversation.state = closing
            await TimelineRepository(session).append(
                shipment_id,
                TimelineEventType.OUTCOME_CONFIRMED,
                {"action": claimed.action.value, "result": result, "attempts": claimed.attempts},
                conversation.id,
            )
            if closing is not None:
                await TimelineRepository(session).append(
                    shipment_id, TimelineEventType.CLOSED, {"reason": closing.value.lower()},
                    conversation.id,
                )  # fmt: skip
        logger.info("outbox_done", outbox_id=claimed.id, action=claimed.action.value, result=result)

    async def _skip(self, claimed: _Claimed, reason: str) -> None:
        """Never sent: the shipment can't take this write. A person tells the customer more."""
        async with self._sessions.begin() as session:
            entry = await session.get_one(OutboxEntry, claimed.id, with_for_update=True)
            entry.status = OutboxStatus.CANCELLED
            entry.last_error = reason
            entry.completed_at = func.now()
            conversation, shipment_id = await self._conversation(session, claimed)
            conversation.needs_human = True
            if conversation.state is ConversationState.WRITING_BACK:
                conversation.state = ConversationState.ESCALATED
            await TimelineRepository(session).append(
                shipment_id,
                TimelineEventType.CLOSED,
                {"reason": "write_skipped", "action": claimed.action.value, "detail": reason},
                conversation.id,
            )
        logger.warning("outbox_skipped", outbox_id=claimed.id, action=claimed.action.value,
                       why=reason)  # fmt: skip

    async def _retry_later(self, claimed: _Claimed, error: Exception, maybe_sent: bool) -> None:
        if claimed.attempts >= self._config.max_attempts:
            await self._give_up(claimed, type(error).__name__)
            return
        delay = self._config.retry_base_s * 2 ** (claimed.attempts - 1)
        async with self._sessions.begin() as session:
            entry = await session.get_one(OutboxEntry, claimed.id, with_for_update=True)
            # Stays IN_PROGRESS when the write may have landed, so the next claim reads back.
            entry.status = OutboxStatus.IN_PROGRESS if maybe_sent else OutboxStatus.PENDING
            entry.next_attempt_at = func.now() + timedelta(seconds=delay)
            entry.last_error = type(error).__name__
        logger.warning(
            "outbox_retry",
            outbox_id=claimed.id,
            action=claimed.action.value,
            attempts=claimed.attempts,
            error=type(error).__name__,
        )

    async def _wait_for_slot(self, claimed: _Claimed) -> None:
        """Our own rate limit held it back. Nothing failed, so no attempt is used up."""
        async with self._sessions.begin() as session:
            entry = await session.get_one(OutboxEntry, claimed.id, with_for_update=True)
            entry.attempts = claimed.attempts - 1
            entry.status = OutboxStatus.IN_PROGRESS if claimed.maybe_sent else OutboxStatus.PENDING
            entry.next_attempt_at = func.now() + timedelta(seconds=self._config.retry_base_s)
        logger.info("outbox_waiting_for_slot", outbox_id=claimed.id, action=claimed.action.value)

    async def _give_up(self, claimed: _Claimed, reason: str) -> None:
        """Dead: a person must look, because the write may or may not have happened."""
        async with self._sessions.begin() as session:
            entry = await session.get_one(OutboxEntry, claimed.id, with_for_update=True)
            entry.status = OutboxStatus.DEAD
            entry.last_error = reason
            entry.completed_at = func.now()
            conversation, shipment_id = await self._conversation(session, claimed)
            conversation.needs_human = True
            if can_transition(conversation.state, ConversationState.ESCALATED) and (
                conversation.state is ConversationState.WRITING_BACK
            ):
                conversation.state = ConversationState.ESCALATED
            await TimelineRepository(session).append(
                shipment_id,
                TimelineEventType.CLOSED,
                {"reason": "write_failed", "action": claimed.action.value, "detail": reason},
                conversation.id,
            )
        logger.error("outbox_dead", outbox_id=claimed.id, action=claimed.action.value, why=reason)

    async def _unfinished(self, conversation_id: uuid.UUID) -> bool:
        async with self._sessions() as session:
            found = await session.scalar(
                select(OutboxEntry.id)
                .where(
                    OutboxEntry.conversation_id == conversation_id,
                    OutboxEntry.status.in_([OutboxStatus.PENDING, OutboxStatus.IN_PROGRESS]),
                )
                .limit(1)
            )
        return found is not None

    @staticmethod
    async def _conversation(session: AsyncSession, claimed: _Claimed) -> tuple[Conversation, int]:
        conversation = await session.get_one(
            Conversation, claimed.conversation_id, with_for_update=True
        )
        return conversation, conversation.shipment_id


def _precheck(action: Action, shipment: dict[str, Any]) -> str | None:
    """None: go ahead. Otherwise why not, or "already_applied" when there is nothing to do."""
    status = str(shipment.get("status") or "").upper()
    if action is Action.RTO and status.startswith("RTO"):
        return "already_applied"
    if status.startswith(_CLOSED):
        return f"shipment_closed:{status}"
    if action is Action.REATTEMPT and status == "REATTEMPT_SCHEDULED":
        # Booked by someone else (ours would make this row maybe_sent): never book twice.
        return "already_booked"
    return None
