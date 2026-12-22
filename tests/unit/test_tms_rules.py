from datetime import date, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.tms.breaker import CircuitBreaker
from app.tms.commands import (
    Command,
    OptOutCustomer,
    Reattempt,
    ReturnToOrigin,
    ShipmentSnapshot,
    Slot,
    SwitchToPrepaid,
    UpdateAddress,
    idempotency_key,
)
from app.tms.dates import IST, allowed_reattempt_dates, check_reattempt_date
from app.tms.errors import InvalidReattemptDate

MONDAY = datetime(2026, 12, 21, 12, 0, tzinfo=IST)
ADDRESS = UpdateAddress(line1="Flat 302", landmark="SBI ATM", city="Pune", pincode="411021")


@pytest.mark.parametrize(
    ("now", "days"),
    [
        (MONDAY, [21, 22, 23, 24]),
        (MONDAY + timedelta(days=3), [24, 25, 26]),  # Thursday: +3 is Sunday
        (MONDAY + timedelta(days=6), [28, 29, 30]),  # Sunday: today is out
        (datetime.fromisoformat("2026-12-21T18:29:59+00:00"), [21, 22, 23, 24]),
        (datetime.fromisoformat("2026-12-21T18:30:00+00:00"), [22, 23, 24, 25]),  # IST midnight
    ],
)
def test_allowed_dates(now: datetime, days: list[int]) -> None:
    assert allowed_reattempt_dates(now) == [date(2026, 12, day) for day in days]


@pytest.mark.parametrize("day", [date(2026, 12, 20), date(2026, 12, 25), date(2026, 12, 27)])
def test_other_dates_are_refused(day: date) -> None:
    with pytest.raises(InvalidReattemptDate):
        check_reattempt_date(day, MONDAY)


def test_a_naive_time_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        allowed_reattempt_dates(datetime(2026, 12, 21))  # noqa: DTZ001


def test_idempotency_key_is_stable_and_specific() -> None:
    booking = Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING)
    key = idempotency_key(7, "AWB1", 1, booking)
    # A fixed value: changing how keys are built would break retries across a deploy.
    assert key == "6b4d7cb04583683cddce4c81bec0310521f89d9bfa7ae12a755d9b4eb5d10dd2"
    others = [
        idempotency_key(7, "AWB2", 1, booking),
        idempotency_key(7, "AWB1", 2, booking),
        idempotency_key(7, "AWB1", 1, booking.model_copy(update={"slot": Slot.MORNING})),
        idempotency_key(7, "AWB1", 1, SwitchToPrepaid()),
        idempotency_key(7, "AWB1", 1, OptOutCustomer()),
        # Another TMS account may have the same AWB: its write must not be taken as a repeat.
        idempotency_key(8, "AWB1", 1, booking),
    ]
    assert len({key, *others}) == 7


@pytest.mark.parametrize("pincode", ["41102", "4110211", "011021", "abcdef"])
def test_malformed_pincode_never_becomes_a_command(pincode: str) -> None:
    with pytest.raises(ValidationError):
        UpdateAddress(line1="a", landmark="b", city="c", pincode=pincode)


@pytest.mark.parametrize(
    ("command", "shipment", "expected"),
    [
        (Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING), {"next_attempt": None}, False),
        (Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING), {}, None),
        (
            Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING),
            {"next_attempt": {"date": "2026-12-22", "slot": "evening"}},
            True,
        ),
        (
            Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING),
            {"next_attempt": {"date": "2026-12-22", "slot": "morning"}},
            False,
        ),
        (ADDRESS, {"address": {"line1": "Flat 302", "pincode": "411021"}}, True),
        (ADDRESS, {"address": {"line1": "Old", "pincode": "411021"}}, False),
        (ADDRESS, {}, None),
        (SwitchToPrepaid(), {"payment_mode": "PREPAID_PENDING"}, True),
        (SwitchToPrepaid(), {"payment_mode": "COD"}, False),
        (SwitchToPrepaid(), {}, None),
        (ReturnToOrigin(reason="refused"), {"status": "RTO_CONFIRMED"}, True),
        (ReturnToOrigin(reason="refused"), {"status": "NDR"}, False),
        (OptOutCustomer(), {"opted_out": True}, True),
        (OptOutCustomer(), {}, None),
    ],
)
def test_reading_a_write_back(
    command: Command, shipment: dict[str, object], expected: bool | None
) -> None:
    assert command.applied(ShipmentSnapshot.model_validate({"awb": "A", **shipment})) is expected


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_breaker_opens_probes_once_and_recovers() -> None:
    clock = Clock()
    breaker = CircuitBreaker(clock=clock)
    for _ in range(5):
        assert breaker.allow()
        breaker.record_failure()
    assert not breaker.allow()
    clock.now = 15
    assert breaker.allow()
    assert not breaker.allow()  # only one probe at a time
    breaker.record_failure()
    clock.now = 29
    assert not breaker.allow()
    clock.now = 30
    assert breaker.allow()
    breaker.record_success()
    assert breaker.allow()
    assert breaker.allow()


def test_breaker_ignores_scattered_failures() -> None:
    clock = Clock()
    breaker = CircuitBreaker(clock=clock)
    for _ in range(20):  # every second call fails
        breaker.record_failure()
        breaker.record_success()
    assert breaker.allow()
    for _ in range(20):  # in a row, but slowly
        clock.now += 10
        breaker.record_failure()
    assert breaker.allow()
