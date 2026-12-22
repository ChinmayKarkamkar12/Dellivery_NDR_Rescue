"""Every chip, in every language, must be read by the rules as what it says."""

from datetime import date, timedelta

import pytest

from app.agent import rules
from app.agent.intents import Intent
from app.agent.policy import Asked, Draft
from app.agent.quick_replies import QuickReply, quick_replies
from app.db.enums import ConversationState, Language, ReasonCode
from app.tms.commands import Slot

TUESDAY = date(2026, 12, 22)
SATURDAY = date(2026, 12, 26)  # tomorrow is Sunday: no deliveries
LANGUAGES = list(Language)
S = ConversationState


def chips(
    asked: Asked,
    reason: ReasonCode = ReasonCode.CUSTOMER_NOT_REACHABLE,
    language: Language = Language.EN,
    today: date = TUESDAY,
    state: ConversationState = S.COLLECTING,
    day: date | None = None,
) -> list[QuickReply]:
    return quick_replies(state, reason, Draft(asked=asked, day=day), language, today)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("today", [TUESDAY, SATURDAY])
def test_day_and_slot_chips_are_read_as_that_day_and_slot(language: Language, today: date) -> None:
    replies = chips(Asked.DAY_AND_SLOT, language=language, today=today)
    assert len(replies) == 4
    for reply in replies:
        reading = rules.read(reply.text, today)
        assert reading.intent is Intent.REATTEMPT, reply
        assert reading.day_offset is not None and reading.slot is not None, reply
        day = today + timedelta(days=reading.day_offset)
        assert day.weekday() != 6 and day > today, reply  # never Sunday, never today
    slots = [rules.read(r.text, today).slot for r in replies]
    assert slots == [Slot.MORNING, Slot.EVENING, Slot.MORNING, Slot.EVENING]


@pytest.mark.parametrize("language", LANGUAGES)
def test_yes_and_no(language: Language) -> None:
    yes, no = chips(Asked.CONFIRM, language=language, state=S.CONFIRMING)
    assert rules.read(yes.text, TUESDAY).intent is Intent.CONFIRM_YES
    assert rules.read(no.text, TUESDAY).intent is Intent.CONFIRM_NO


@pytest.mark.parametrize("language", LANGUAGES)
def test_slot_chips_keep_the_chosen_day(language: Language) -> None:
    thursday = date(2026, 12, 24)
    replies = chips(Asked.SLOT, language=language, day=thursday)
    readings = [rules.read(r.text, TUESDAY) for r in replies]
    assert [r.slot for r in readings] == list(Slot)
    assert {r.day_offset for r in readings} == {2}


@pytest.mark.parametrize("language", LANGUAGES)
def test_day_chips(language: Language) -> None:
    replies = chips(Asked.DAY, language=language, today=SATURDAY)
    offsets = [rules.read(r.text, SATURDAY).day_offset for r in replies]
    assert offsets == [0, 2, 3]  # Saturday, Monday, Tuesday: Sunday skipped


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize(
    ("reason", "asked", "intents"),
    [
        (ReasonCode.CUSTOMER_REFUSED, Asked.WANTS_IT,
         [Intent.REATTEMPT, Intent.PREPAID, Intent.RTO]),
        (ReasonCode.CUSTOMER_NOT_REACHABLE, Asked.WANTS_IT,
         [Intent.REATTEMPT, Intent.REATTEMPT, Intent.RTO]),
        (ReasonCode.COD_NOT_READY, Asked.NOTHING, [Intent.PREPAID, Intent.REATTEMPT]),
    ],
)  # fmt: skip
def test_opening_chips(
    language: Language, reason: ReasonCode, asked: Asked, intents: list[Intent]
) -> None:
    replies = chips(asked, reason=reason, language=language, state=S.OPENED)
    assert [rules.read(r.text, TUESDAY).intent for r in replies] == intents, replies


@pytest.mark.parametrize(
    "asked", [Asked.ADDRESS, Asked.PINCODE, Asked.LANDMARK, Asked.HOUSE_NUMBER]
)
def test_no_chips_where_only_typing_will_do(asked: Asked) -> None:
    assert chips(asked) == []


@pytest.mark.parametrize(
    "state", [S.RESOLVED, S.RTO_CONFIRMED, S.OPTED_OUT, S.CLOSED_ABUSE, S.ESCALATED, S.WRITING_BACK]
)
def test_no_chips_once_the_bot_is_not_asking(state: ConversationState) -> None:
    assert chips(Asked.CONFIRM, state=state) == []
