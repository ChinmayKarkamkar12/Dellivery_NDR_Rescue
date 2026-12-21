from typing import Any

import pytest

from app.tms.priority import contact_priority
from tests.factories import ndr_event


@pytest.mark.parametrize(
    ("more_urgent", "less_urgent"),
    [
        ({"cod_amount": 1500}, {"cod_amount": 200}),
        ({"attempt_no": 2}, {"attempt_no": 1}),
        ({"attempt_no": 3}, {"attempt_no": 2}),
        ({"reason_code": "ADDRESS_ISSUE"}, {"reason_code": "CUSTOMER_REFUSED"}),
        ({"attempt_no": 2, "cod_amount": 200}, {"attempt_no": 1, "cod_amount": 1600}),
    ],
)
def test_order(more_urgent: dict[str, Any], less_urgent: dict[str, Any]) -> None:
    assert contact_priority(ndr_event(**more_urgent)) > contact_priority(ndr_event(**less_urgent))


def test_score_stays_between_0_and_100() -> None:
    top = ndr_event(cod_amount=10**9, attempt_no=99, reason_code="ADDRESS_ISSUE")
    bottom = ndr_event(cod_amount=0, reason_code="CUSTOMER_REFUSED")
    assert contact_priority(top) == 100
    assert contact_priority(bottom) == 0
