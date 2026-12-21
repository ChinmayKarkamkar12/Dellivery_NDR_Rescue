from typing import Any

from app.tms.models import NdrEventPayload


def ndr_event(number: int = 1, **overrides: Any) -> NdrEventPayload:
    """A made-up NDR. No real customer data."""
    payload: dict[str, Any] = {
        "ndr_id": f"NDR{number}",
        "awb": f"AWB{number}",
        "brand": f"Brand {number % 10}",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "No answer",
        "attempt_no": 1,
        "attempted_at": "2026-12-13T10:57:03.180Z",
        "payment_mode": "COD",
        "cod_amount": 499,
        "customer": {
            "name": "Asha Testname",
            "phone": f"9{number:09d}",
            "preferred_language": None,
        },
        "address": {"line1": "1, Test Lane", "city": "Pune", "pincode": "411021"},
        "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
    }
    return NdrEventPayload.model_validate(payload | overrides)
