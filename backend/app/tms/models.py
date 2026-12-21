"""Shapes of TMS payloads."""

from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.core.security import normalise_phone
from app.db.enums import Language, ReasonCode


class _TmsModel(BaseModel):
    # Ignore unknown fields, so the TMS can add some without breaking us.
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)


class Customer(_TmsModel):
    name: str
    phone: str
    preferred_language: Language | None = None

    @field_validator("phone")
    @classmethod
    def _must_be_a_mobile_number(cls, value: str) -> str:
        normalise_phone(value)  # raises, so one bad number is skipped instead of failing a page
        return value


class Address(_TmsModel):
    line1: str
    city: str
    pincode: str = Field(pattern=r"^[1-9]\d{5}$")
    landmark: str | None = None


class NdrEventPayload(_TmsModel):
    ndr_id: str
    awb: str
    brand: str
    reason_code: ReasonCode
    courier_remark: str
    attempt_no: int = Field(gt=0)
    attempted_at: AwareDatetime
    payment_mode: str
    cod_amount: int = Field(ge=0, description="Whole rupees")
    customer: Customer
    address: Address
    items: list[dict[str, Any]]
