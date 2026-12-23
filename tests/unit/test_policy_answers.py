"""Answers the playbook must take in the customer's own words, found by the eval."""

from datetime import date

import pytest

from app.agent.extraction import Extraction
from app.agent.policy import Asked, Decision, Draft, Turn, decide
from app.agent.rules import read
from app.db.enums import Action, ConversationState, ReasonCode
from app.tms.commands import Slot

TODAY = date(2026, 12, 22)


def turn(text: str, draft: Draft, state: ConversationState) -> Decision:
    found = read(text, TODAY)
    reading = Extraction(
        intent=found.intent,
        source="rules",
        day_offset=found.day_offset,
        slot=found.slot,
        address_line1=found.address_line1,
        landmark=found.landmark,
        pincode=found.pincode,
        out_of_hours=found.out_of_hours,
    )
    return decide(Turn(state, ReasonCode.ADDRESS_ISSUE, draft, reading, text, TODAY, True, "Pune"))


def confirming(action: Action) -> Draft:
    day = TODAY if action is Action.REATTEMPT else None
    slot = Slot.MORNING if action is Action.REATTEMPT else None
    return Draft(action=action, day=day, slot=slot, asked=Asked.CONFIRM)


@pytest.mark.parametrize(
    ("text", "action"),
    [
        ("yes cancel it", Action.RTO),
        ("ok return it", Action.RTO),
        ("haan cancel kar do", Action.RTO),
        ("yes I'll pay online", Action.PREPAID),
        ("haan kar do", Action.RTO),
        ("ok go ahead", Action.REATTEMPT),
    ],
)
def test_a_yes_that_repeats_the_request_confirms_it(text: str, action: Action) -> None:
    assert turn(text, confirming(action), ConversationState.CONFIRMING).write is action


@pytest.mark.parametrize(
    "text",
    [
        "ok don't cancel it",
        "yes but don't return it",
        "cancel it",  # no yes: asked once more
        "ok wait, cancel",
        "yes return it tomorrow evening",
        "ok online",  # a different action from the one read back
    ],
)
def test_anything_less_clear_writes_nothing(text: str) -> None:
    assert turn(text, confirming(Action.RTO), ConversationState.CONFIRMING).write is None


def test_an_address_sent_a_piece_at_a_time_is_put_together() -> None:
    draft, state = Draft(asked=Asked.ADDRESS), ConversationState.OPENED
    for text in ("Flat 3, Orchid Society, Baner Road", "near Baner police station", "411045"):
        decision = turn(text, draft, state)
        draft, state = decision.draft, decision.state

    assert (draft.line1, draft.landmark, draft.pincode) == (
        "Flat 3, Orchid Society, Baner Road",
        "Baner police station",
        "411045",
    )
    assert state is ConversationState.CONFIRMING


@pytest.mark.parametrize("text", ["why?", "I am at work till 6", "what do you need"])
def test_a_non_address_is_not_taken_as_one(text: str) -> None:
    assert turn(text, Draft(asked=Asked.ADDRESS), ConversationState.OPENED).draft.line1 is None
