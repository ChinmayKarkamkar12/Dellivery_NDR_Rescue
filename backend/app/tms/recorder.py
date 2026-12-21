"""Write every TMS call about a shipment to its timeline."""

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.db.enums import TimelineEventType
from app.db.repositories import ShipmentRepository, TimelineRepository
from app.tms.client import CallOutcome, CallRecord

logger = get_logger(__name__)


class TimelineRecorder:
    """Uses its own transaction, so a call stays on record even if the caller rolls back."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], tms_account_id: int) -> None:
        self._sessions = sessions
        self._account = tms_account_id

    async def __call__(self, record: CallRecord) -> None:
        if record.awb is None:
            return
        try:
            async with self._sessions.begin() as session:
                shipment_id = await ShipmentRepository(session).id_for(self._account, record.awb)
                if shipment_id is None:
                    return  # first contact with this shipment, before it is stored
                await TimelineRepository(session).append(
                    shipment_id,
                    _event_type(record),
                    {
                        "operation": record.operation,
                        "attempt": record.attempt,
                        "outcome": record.outcome.value,
                        "status": record.status,
                        "duration_ms": record.duration_ms,
                    },
                )
        except (SQLAlchemyError, OSError) as error:
            # Failing here would make a finished write look unfinished.
            logger.error("tms_call_not_recorded", error=type(error).__name__)


def _event_type(record: CallRecord) -> TimelineEventType:
    if record.outcome is CallOutcome.RECONCILED:
        return TimelineEventType.TMS_RECONCILED
    return TimelineEventType.TMS_RETRY if record.attempt > 1 else TimelineEventType.TMS_CALL
