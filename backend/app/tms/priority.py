"""Who to contact first when there isn't time for everyone."""

from app.db.enums import ReasonCode
from app.tms.models import NdrEventPayload

_FULL_VALUE_RUPEES = 2000  # the pilot data tops out at 1,649

# How likely a chat is to fix it.
_REASON_POINTS = {
    ReasonCode.ADDRESS_ISSUE: 20,
    ReasonCode.FUTURE_DELIVERY_REQUESTED: 20,
    ReasonCode.COD_NOT_READY: 20,
    ReasonCode.CUSTOMER_NOT_REACHABLE: 10,
    ReasonCode.CUSTOMER_REFUSED: 0,
}


def contact_priority(event: NdrEventPayload) -> int:
    """0 to 100, higher first: up to 40 for value, 40 for attempts used and 20 for the reason."""
    value = min(event.cod_amount, _FULL_VALUE_RUPEES) * 40 // _FULL_VALUE_RUPEES
    attempts = {1: 0, 2: 30}.get(event.attempt_no, 40)
    return value + attempts + _REASON_POINTS[event.reason_code]
