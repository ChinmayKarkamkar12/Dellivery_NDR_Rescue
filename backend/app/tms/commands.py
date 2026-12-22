"""The five shipment writes, and how to tell from a shipment whether one was applied.

Field names and values were checked against the sandbox; see docs/tms-api.md. If one goes
missing, the answer is None ("can't tell"), never a false "not applied".
"""

import hashlib
import json
from datetime import date
from enum import StrEnum
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import Action


class Slot(StrEnum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)


class NextAttempt(_Lenient):
    date: str
    slot: str


class SnapshotAddress(_Lenient):
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None


class ShipmentSnapshot(_Lenient):
    awb: str
    status: str | None = None
    payment_mode: str | None = None
    address: SnapshotAddress | None = None
    next_attempt: NextAttempt | None = None
    opted_out: bool | None = None

    def has(self, field: str) -> bool:
        return field in self.model_fields_set


class Command(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    action: ClassVar[Action]
    path: ClassVar[str]

    def body(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)

    def applied(self, shipment: ShipmentSnapshot) -> bool | None:
        """True or False if the shipment shows it, None if it can't be told."""
        raise NotImplementedError


class Reattempt(Command):
    action = Action.REATTEMPT
    path = "reattempt"

    date: date
    slot: Slot
    note: str | None = None

    def applied(self, shipment: ShipmentSnapshot) -> bool | None:
        if not shipment.has("next_attempt"):
            return None
        booked = shipment.next_attempt
        return booked is not None and (booked.date[:10], booked.slot) == (
            self.date.isoformat(),
            self.slot.value,
        )


class UpdateAddress(Command):
    action = Action.ADDRESS_UPDATE
    path = "address"

    line1: str = Field(min_length=1)
    landmark: str = Field(min_length=1)
    city: str = Field(min_length=1)
    pincode: str = Field(pattern=r"^[1-9]\d{5}$")

    def applied(self, shipment: ShipmentSnapshot) -> bool | None:
        address = shipment.address
        if address is None or address.line1 is None or address.pincode is None:
            return None
        return (address.line1, address.pincode) == (self.line1, self.pincode)


class SwitchToPrepaid(Command):
    action = Action.PREPAID
    path = "payment-mode"

    def body(self) -> dict[str, Any]:
        return {"mode": "prepaid"}

    def applied(self, shipment: ShipmentSnapshot) -> bool | None:
        mode = shipment.payment_mode
        # PREPAID_PENDING until the customer pays.
        return None if mode is None else mode.upper().startswith("PREPAID")


class ReturnToOrigin(Command):
    action = Action.RTO
    path = "rto"

    reason: str = Field(min_length=1)

    def applied(self, shipment: ShipmentSnapshot) -> bool | None:
        status = shipment.status
        return None if status is None else status.upper().startswith("RTO")


class OptOutCustomer(Command):
    action = Action.OPT_OUT
    path = "opt-out"

    def applied(self, shipment: ShipmentSnapshot) -> bool | None:
        return shipment.opted_out


def idempotency_key(tms_account_id: int, awb: str, attempt_no: int, command: Command) -> str:
    """The same decision for the same NDR attempt always gives the same key.

    Scoped to the TMS account: two accounts can hold the same AWB, and the outbox keys are unique
    across all of them.
    """
    parts = [tms_account_id, awb, attempt_no, command.action.value, command.body()]
    canonical = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()
