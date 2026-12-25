"""Finds silent customers whose reminder is due and hands each to the orchestrator.

Safe to run in many processes at once: each conversation is handled under its lock and with
its row locked, the `reminder_sent_at` flag is checked inside that, and a unique index on the
timeline refuses a second `reminder_sent` for one conversation.
"""

import asyncio
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.lock import LockTimeout
from app.agent.orchestrator import Orchestrator
from app.core.logging import get_logger
from app.db.enums import ConversationState
from app.db.models import Conversation

logger = get_logger(__name__)

_WAITING = (ConversationState.OPENED, ConversationState.COLLECTING, ConversationState.CONFIRMING)
# A conversation whose reminder failed is tried again this much later, so it can't hold up the
# rest or be retried in a tight loop.
RETRY_AFTER = timedelta(minutes=5)
MAX_PER_PASS = 5000


class ReminderSweeper:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        orchestrator: Orchestrator,
        *,
        interval_s: float = 15.0,
        batch: int = 100,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        on_no_response: Callable[[uuid.UUID], Awaitable[object]] | None = None,
    ) -> None:
        self._sessions = sessions
        self._orchestrator = orchestrator
        self._interval_s = interval_s
        self._batch = batch
        self._now = now
        self._on_no_response = on_no_response

    async def due(self, seen: set[uuid.UUID]) -> list[uuid.UUID]:
        async with self._sessions() as session:
            query = (
                select(Conversation.id)
                .where(
                    Conversation.state.in_(_WAITING),
                    Conversation.reminder_due_at <= self._now(),
                    Conversation.bot_paused.is_(False),
                )
                .order_by(Conversation.reminder_due_at, Conversation.id)
                .limit(self._batch)
            )
            if seen:
                query = query.where(Conversation.id.not_in(seen))
            return list((await session.scalars(query)).all())

    async def sweep(self) -> dict[str, int]:
        """One pass over everything due. Counts reminded, no_response, busy, failed, skipped."""
        counts: Counter[str] = Counter()
        seen: set[uuid.UUID] = set()
        while len(seen) < MAX_PER_PASS and (batch := await self.due(seen)):
            for conversation_id in batch:
                seen.add(conversation_id)
                counts[await self._one(conversation_id)] += 1
        if counts:
            logger.info("reminder_sweep", **counts)
        return dict(counts)

    async def _one(self, conversation_id: uuid.UUID) -> str:
        try:
            outcome = await self._orchestrator.remind(conversation_id) or "skipped"
        except LockTimeout:
            return "busy"  # the customer is mid-turn; their message resets the clock
        except Exception:
            logger.exception("reminder_failed", conversation_id=str(conversation_id))
            async with self._sessions.begin() as session:
                await session.execute(
                    update(Conversation)
                    .where(Conversation.id == conversation_id)
                    .values(reminder_due_at=self._now() + RETRY_AFTER)
                )
            return "failed"
        if outcome == "no_response" and self._on_no_response is not None:
            try:
                await self._on_no_response(conversation_id)
            except Exception:
                logger.exception("voice_call_error", conversation_id=str(conversation_id))
        return outcome

    async def run(self) -> None:
        """Until cancelled. One bad pass is logged and the next one tries again."""
        while True:
            try:
                await self.sweep()
            except Exception:
                logger.exception("reminder_sweep_failed")
            await asyncio.sleep(self._interval_s)
