"""The console's login cookie, and the metrics against a fixture counted by hand."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.console.metrics import Record, calculate, cost_of, percentile
from app.core.security import ConsoleSessions
from app.db.enums import Action
from app.db.enums import ConversationState as S


def test_session_cookie_opens_only_until_it_expires() -> None:
    sessions = ConsoleSessions("k" * 32)
    token = sessions.token("ops", expires_at=1000)

    assert sessions.user(token, now=999) == "ops"
    assert sessions.user(token, now=1000) is None


@pytest.mark.parametrize("forged", ["", "abc", "abc.def", "!!.!!", "x" * 500])
def test_session_cookie_rejects_forgeries(forged: str) -> None:
    assert ConsoleSessions("k" * 32).user(forged, now=0) is None


def test_session_cookie_from_another_key_is_refused() -> None:
    token = ConsoleSessions("k" * 32).token("ops", expires_at=1000)

    assert ConsoleSessions("j" * 32).user(token, now=0) is None


START = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)  # 22 Dec, 01:30 IST


def record(
    state: S,
    *,
    reason: str = "CUSTOMER_NOT_REACHABLE",
    language: str | None = "en",
    brand: str = "A",
    contacted: bool = True,
    replied: bool = False,
    confirmed: bool = False,
    by: Action | None = None,
    minutes: int | None = None,
) -> Record:
    return Record(
        reason_code=reason,
        language=language,
        brand=brand,
        state=state,
        created_at=START,
        contacted=contacted,
        replied=replied,
        confirmed=confirmed,
        resolved_by=by,
        resolved_at=None if minutes is None else START + timedelta(minutes=minutes),
    )


FIXTURE = [
    record(S.RESOLVED, replied=True, confirmed=True, by=Action.REATTEMPT, minutes=10),
    record(S.RESOLVED, replied=True, confirmed=True, by=Action.ADDRESS_UPDATE, minutes=20),
    record(S.RESOLVED, replied=True, confirmed=True, by=Action.PREPAID, minutes=30, brand="B"),
    record(S.RTO_CONFIRMED, replied=True, confirmed=True, by=Action.RTO, minutes=40, brand="B"),
    # Opted out after a booking: still rescued.
    record(S.OPTED_OUT, replied=True, confirmed=True, by=Action.REATTEMPT, minutes=50),
    record(S.OPTED_OUT, replied=True, language="hi"),
    record(S.CLOSED_ABUSE, replied=True),
    record(S.ESCALATED, replied=True, confirmed=True, language="ta"),
    record(S.NO_RESPONSE, language=None, reason="ADDRESS_ISSUE"),
    record(S.OPENED, reason="ADDRESS_ISSUE"),
    record(S.NEW, contacted=False, brand="B"),
]


def test_metrics_match_a_hand_count() -> None:
    numbers = calculate(FIXTURE)

    assert (numbers.ndrs, numbers.contacted, numbers.replied) == (11, 10, 8)
    assert (numbers.confirmed, numbers.resolved, numbers.rescued) == (6, 5, 4)
    assert numbers.rescued_pct == 40.0  # 4 of 10 contacted
    assert numbers.median_resolve_s == 30 * 60  # 10, 20, 30, 40, 50 minutes
    assert numbers.p90_resolve_s == 46 * 60  # between 40 and 50
    assert (numbers.saved_low_inr, numbers.saved_high_inr) == (600, 800)
    assert numbers.outcomes == {
        "reattempt": 2,
        "address_update": 1,
        "prepaid": 1,
        "rto": 1,
        "opted_out": 1,
        "abuse": 1,
        "handed_to_person": 1,
        "no_response": 1,
        "in_progress": 1,
    }
    brands = {g.name: (g.contacted, g.rescued, g.rescued_pct) for g in numbers.by_brand}
    assert brands == {"A": (8, 3, 37.5), "B": (2, 1, 50.0)}
    assert {g.name: g.contacted for g in numbers.by_language} == {
        "en": 7, "hi": 1, "ta": 1, "unknown": 1,
    }  # fmt: skip
    assert [(g.name, g.contacted) for g in numbers.by_day] == [("2026-12-22", 10)]  # IST


def test_metrics_of_nothing_claim_nothing() -> None:
    numbers = calculate([])

    assert numbers.contacted == 0
    assert numbers.rescued_pct is None
    assert numbers.median_resolve_s is None


def test_percentile_of_one_value_is_that_value() -> None:
    assert percentile([7.0], 0.9) == 7.0


def test_cost_per_rescue_matches_a_hand_count() -> None:
    rescued = record(S.RESOLVED, by=Action.REATTEMPT, minutes=1)
    silent = record(S.NO_RESPONSE)
    records = [
        replace(rescued, messages_out=3, llm_cost_usd=0.001),
        replace(silent, messages_out=2),
    ]

    cost = cost_of(records, usd_inr=88, message_inr=0.15)

    # 0.001 USD = 0.088 INR; 5 messages = 0.75 INR; one rescue carries both conversations.
    assert (cost.llm_inr, cost.messages, cost.messaging_inr) == (0.09, 5, 0.75)
    assert cost.total_inr == cost.per_rescue_inr == 0.84
    assert cost_of([silent], 88, 0.15).per_rescue_inr is None
