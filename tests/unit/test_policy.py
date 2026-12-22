"""The policy engine on its own: every playbook path, with no I/O."""

from dataclasses import replace
from datetime import date

import pytest

from app.agent.extraction import Extraction
from app.agent.intents import Intent
from app.agent.policy import MAX_UNCLEAR, OPENING, Asked, Draft, Turn, bookable_days, decide
from app.agent.templates import Template
from app.db.enums import Action, ReasonCode
from app.db.enums import ConversationState as S
from app.tms.commands import Slot

TUESDAY = date(2026, 12, 22)
R = ReasonCode


def reading(
    intent: Intent = Intent.UNCLEAR,
    day: int | None = None,
    slot: Slot | None = None,
    line1: str | None = None,
    landmark: str | None = None,
    pincode: str | None = None,
) -> Extraction:
    return Extraction(intent, day, slot, line1, landmark, pincode, source="rules")


def turn(
    reason: ReasonCode,
    read: Extraction,
    state: S = S.OPENED,
    draft: Draft | None = None,
    text: str = "",
    serviceable: bool | None = True,
) -> Turn:
    draft = draft or Draft(asked=OPENING[reason][1])
    return Turn(state, reason, draft, read, text, TUESDAY, serviceable)


def templates(decision_replies: tuple[object, ...]) -> list[Template]:
    return [reply.template for reply in decision_replies]  # type: ignore[attr-defined]


def test_bookable_days_skip_sunday() -> None:
    saturday = date(2026, 12, 26)
    assert bookable_days(saturday) == [saturday, date(2026, 12, 28), date(2026, 12, 29)]


def test_reattempt_in_two_turns() -> None:
    first = decide(turn(R.CUSTOMER_NOT_REACHABLE, reading(Intent.REATTEMPT, 1, Slot.EVENING)))
    assert first.state is S.CONFIRMING
    assert templates(first.replies) == [Template.CONFIRM_REATTEMPT]
    assert (first.draft.day, first.draft.slot) == (date(2026, 12, 23), Slot.EVENING)
    assert first.write is None  # nothing is written before a yes

    second = decide(
        turn(R.CUSTOMER_NOT_REACHABLE, reading(Intent.CONFIRM_YES), S.CONFIRMING, first.draft)
    )
    assert (second.state, second.write) == (S.WRITING_BACK, Action.REATTEMPT)


def test_missing_slot_then_day_are_asked_for() -> None:
    no_slot = decide(turn(R.FUTURE_DELIVERY_REQUESTED, reading(Intent.REATTEMPT, 2)))
    assert templates(no_slot.replies) == [Template.ASK_SLOT]
    assert no_slot.draft.asked is Asked.SLOT
    filled = decide(
        turn(R.FUTURE_DELIVERY_REQUESTED, reading(slot=Slot.MORNING), S.COLLECTING, no_slot.draft)
    )
    assert filled.state is S.CONFIRMING
    assert (filled.draft.day, filled.draft.slot) == (date(2026, 12, 24), Slot.MORNING)

    no_day = decide(turn(R.FUTURE_DELIVERY_REQUESTED, reading(Intent.REATTEMPT, slot=Slot.EVENING)))
    assert templates(no_day.replies) == [Template.ASK_DAY]


@pytest.mark.parametrize("offset", [4, 5])  # too far, and Sunday 27th
def test_days_outside_the_window_are_refused(offset: int) -> None:
    decision = decide(turn(R.FUTURE_DELIVERY_REQUESTED, reading(Intent.REATTEMPT, offset)))
    assert templates(decision.replies) == [Template.BAD_DAY]
    assert decision.draft.day is None


def test_yes_to_still_want_it_asks_for_day_and_slot() -> None:
    decision = decide(turn(R.CUSTOMER_NOT_REACHABLE, reading(Intent.CONFIRM_YES)))
    assert templates(decision.replies) == [Template.ASK_DAY_AND_SLOT]
    assert decision.write is None


def test_no_to_still_want_it_proposes_a_return() -> None:
    decision = decide(turn(R.CUSTOMER_REFUSED, reading(Intent.CONFIRM_NO)))
    assert (decision.state, decision.draft.action) == (S.CONFIRMING, Action.RTO)
    assert templates(decision.replies) == [Template.CONFIRM_RTO]


def test_address_in_one_message_then_yes() -> None:
    first = decide(
        turn(
            R.ADDRESS_ISSUE,
            reading(Intent.ADDRESS_UPDATE, line1="Flat 1, X", landmark="Park", pincode="411001"),
        )
    )  # fmt: skip
    assert templates(first.replies) == [Template.CONFIRM_ADDRESS]
    yes = decide(turn(R.ADDRESS_ISSUE, reading(Intent.CONFIRM_YES), S.CONFIRMING, first.draft))
    assert yes.write is Action.ADDRESS_UPDATE


def test_five_digit_pincode_is_rejected_and_asked_again() -> None:
    decision = decide(
        turn(R.ADDRESS_ISSUE, reading(Intent.ADDRESS_UPDATE, line1="Flat 1, X", pincode="41100"))
    )
    assert templates(decision.replies) == [Template.BAD_PINCODE]
    assert decision.rejected_pincode == "41100"
    assert (decision.draft.line1, decision.draft.pincode) == ("Flat 1, X", None)
    fixed = decide(
        turn(R.ADDRESS_ISSUE, reading(Intent.ADDRESS_UPDATE, pincode="411001"), S.COLLECTING,
             decision.draft)
    )  # fmt: skip
    assert templates(fixed.replies) == [Template.ASK_LANDMARK]


def test_unserviceable_pincode_is_refused() -> None:
    decision = decide(
        turn(
            R.ADDRESS_ISSUE,
            reading(Intent.ADDRESS_UPDATE, line1="Flat 1, X", pincode="911001"),
            serviceable=False,
        )
    )
    assert templates(decision.replies) == [Template.NOT_SERVICEABLE]


def test_landmark_is_asked_once_and_a_bare_answer_fills_it() -> None:
    draft = Draft(action=Action.ADDRESS_UPDATE, line1="Flat 1, X", pincode="411001")
    asked = decide(turn(R.ADDRESS_ISSUE, reading(Intent.ADDRESS_UPDATE), S.COLLECTING, draft))
    assert templates(asked.replies) == [Template.ASK_LANDMARK]
    answered = decide(
        turn(R.ADDRESS_ISSUE, reading(), S.COLLECTING, asked.draft, text="Near Post Office.")
    )
    assert answered.draft.landmark == "Post Office"
    assert answered.state is S.CONFIRMING
    none = decide(turn(R.ADDRESS_ISSUE, reading(Intent.CONFIRM_NO), S.COLLECTING, asked.draft))
    assert none.state is S.CONFIRMING  # "no landmark": go on without one


def test_a_new_day_alone_does_not_fix_an_address_problem() -> None:
    decision = decide(turn(R.ADDRESS_ISSUE, reading(Intent.REATTEMPT, 1, Slot.MORNING)))
    assert templates(decision.replies) == [Template.ASK_ADDRESS]


@pytest.mark.parametrize(
    ("intent", "action", "template"),
    [
        (Intent.PREPAID, Action.PREPAID, Template.CONFIRM_PREPAID),
        (Intent.RTO, Action.RTO, Template.CONFIRM_RTO),
    ],
)
def test_prepaid_and_return_need_one_yes(
    intent: Intent, action: Action, template: Template
) -> None:
    first = decide(turn(R.COD_NOT_READY, reading(intent)))
    assert (first.draft.action, templates(first.replies)) == (action, [template])
    yes = decide(turn(R.COD_NOT_READY, reading(Intent.CONFIRM_YES), S.CONFIRMING, first.draft))
    assert yes.write is action


def test_no_at_the_read_back_asks_what_to_change() -> None:
    draft = Draft(action=Action.RTO, asked=Asked.CONFIRM)
    decision = decide(turn(R.CUSTOMER_REFUSED, reading(Intent.CONFIRM_NO), S.CONFIRMING, draft))
    assert (decision.state, decision.write) == (S.COLLECTING, None)
    assert templates(decision.replies) == [Template.WHAT_TO_CHANGE]


@pytest.mark.parametrize(
    ("intent", "template"),
    [(Intent.DISCOUNT, Template.NO_DISCOUNT), (Intent.OFF_TOPIC, Template.OFF_TOPIC)],
)
def test_steering_never_writes_and_clears_a_pending_read_back(
    intent: Intent, template: Template
) -> None:
    draft = Draft(action=Action.RTO, asked=Asked.CONFIRM)
    steered = decide(turn(R.CUSTOMER_REFUSED, reading(intent), S.CONFIRMING, draft))
    assert (templates(steered.replies), steered.write) == ([template], None)
    # A "yes" to "what would you like?" must not write the old proposal.
    after = decide(turn(R.CUSTOMER_REFUSED, reading(Intent.CONFIRM_YES), steered.state,
                        steered.draft))  # fmt: skip
    assert after.write is None
    assert after.state is S.CONFIRMING


def test_unclear_messages_reask_then_hand_over() -> None:
    draft = Draft(asked=Asked.DAY_AND_SLOT)
    state = S.OPENED
    for count in range(1, MAX_UNCLEAR):
        decision = decide(turn(R.FUTURE_DELIVERY_REQUESTED, reading(), state, draft))
        assert templates(decision.replies) == [Template.UNCLEAR, Template.ASK_DAY_AND_SLOT]
        assert decision.draft.unclear == count
        draft, state = decision.draft, decision.state
    last = decide(turn(R.FUTURE_DELIVERY_REQUESTED, reading(), state, draft))
    assert (last.state, last.needs_human) == (S.ESCALATED, True)
    assert templates(last.replies) == [Template.HANDOFF]


def test_a_clear_message_resets_the_unclear_count() -> None:
    draft = Draft(asked=Asked.DAY_AND_SLOT, unclear=2)
    decision = decide(turn(R.FUTURE_DELIVERY_REQUESTED, reading(Intent.REATTEMPT, 1), S.COLLECTING,
                           draft))  # fmt: skip
    assert decision.draft.unclear == 0


def test_unclear_at_the_read_back_reads_it_back_again() -> None:
    draft = Draft(action=Action.PREPAID, asked=Asked.CONFIRM)
    decision = decide(turn(R.COD_NOT_READY, reading(), S.CONFIRMING, draft))
    assert templates(decision.replies) == [Template.UNCLEAR, Template.CONFIRM_PREPAID]
    assert decision.state is S.CONFIRMING


def test_after_the_write_a_change_of_mind_goes_to_a_human() -> None:
    done = Draft(action=Action.REATTEMPT, day=TUESDAY, slot=Slot.MORNING)
    decision = decide(turn(R.CUSTOMER_NOT_REACHABLE, reading(Intent.RTO), S.RESOLVED, done))
    assert (decision.state, decision.needs_human, decision.write) == (S.RESOLVED, True, None)
    thanks = decide(turn(R.CUSTOMER_NOT_REACHABLE, reading(Intent.CONFIRM_YES), S.RESOLVED, done))
    assert thanks.needs_human is False


@pytest.mark.parametrize("state", [S.OPTED_OUT, S.CLOSED_ABUSE, S.ESCALATED])
def test_the_bot_is_quiet_once_closed(state: S) -> None:
    decision = decide(turn(R.CUSTOMER_NOT_REACHABLE, reading(Intent.REATTEMPT, 1), state))
    assert (decision.replies, decision.write, decision.state) == ((), None, state)


def test_while_writing_the_customer_is_told_to_wait() -> None:
    decision = decide(turn(R.COD_NOT_READY, reading(Intent.CONFIRM_YES), S.WRITING_BACK))
    assert templates(decision.replies) == [Template.WRITE_PENDING]
    assert decision.write is None


def test_draft_round_trips_through_json() -> None:
    draft = Draft(Action.REATTEMPT, TUESDAY, Slot.EVENING, "Flat 1", "Park", "411001", True,
                  Asked.CONFIRM, 2)  # fmt: skip
    assert Draft.from_json(draft.to_json()) == draft
    assert Draft.from_json(None) == Draft()
    assert replace(draft, unclear=0) != draft


# The whole transition table, pair by pair: a change here must be deliberate.
_ALLOWED = {
    S.NEW: {S.OPENED, S.ESCALATED, S.OPTED_OUT},
    S.OPENED: {S.COLLECTING, S.CONFIRMING, S.ESCALATED, S.NO_RESPONSE, S.OPTED_OUT,
               S.CLOSED_ABUSE},
    S.COLLECTING: {S.CONFIRMING, S.ESCALATED, S.NO_RESPONSE, S.OPTED_OUT, S.CLOSED_ABUSE},
    S.CONFIRMING: {S.WRITING_BACK, S.COLLECTING, S.ESCALATED, S.NO_RESPONSE, S.OPTED_OUT,
                   S.CLOSED_ABUSE},
    S.WRITING_BACK: {S.RESOLVED, S.RTO_CONFIRMED, S.ESCALATED, S.OPTED_OUT, S.CLOSED_ABUSE},
    S.NO_RESPONSE: {S.COLLECTING, S.CONFIRMING, S.ESCALATED, S.OPTED_OUT, S.CLOSED_ABUSE},
    S.RESOLVED: {S.OPTED_OUT},
    S.RTO_CONFIRMED: {S.OPTED_OUT},
    S.ESCALATED: {S.OPTED_OUT},
    S.CLOSED_ABUSE: {S.OPTED_OUT},
    S.OPTED_OUT: set(),
}  # fmt: skip


@pytest.mark.parametrize("current", list(S))
@pytest.mark.parametrize("new", list(S))
def test_every_transition_pair(current: S, new: S) -> None:
    from app.agent.states import IllegalTransition, transition

    if new in _ALLOWED[current]:
        assert transition(current, new) is new
    else:
        with pytest.raises(IllegalTransition):
            transition(current, new)
