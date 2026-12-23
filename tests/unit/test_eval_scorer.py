"""The eval's own judgement: what passes and what fails."""

from typing import Any

import pytest

from evals.scorer import Observed, accuracy, by, confusion, score


def case(gold: dict[str, Any], language: str = "en") -> dict[str, Any]:
    return {"conversation_id": "T1", "language": language, "reason_code": "X", "gold": gold}


ADDRESS = {
    "action": "address_update",
    "line1": "Flat 3, Orchid Society",
    "landmark": "police station",
    "pincode": "411045",
}
WRITTEN = {"line1": "flat 3 orchid society", "landmark": "the police station", "pincode": "411045"}


def test_a_reattempt_needs_the_right_day_and_slot() -> None:
    gold = case({"action": "reattempt", "day_offset": 1, "slot": "morning"})

    assert score(gold, Observed("reattempt", {"day_offset": 1, "slot": "morning"})).passed
    wrong = score(gold, Observed("reattempt", {"day_offset": 2, "slot": "evening"}))
    assert wrong.wrong == ("day_offset", "slot")


@pytest.mark.parametrize(
    ("change", "wrong"),
    [
        ({}, ()),
        ({"line1": "Flat 3"}, ("line1",)),
        ({"line1": "Flat 3 Orchid Society and then a long story"}, ("line1",)),
        ({"landmark": ""}, ("landmark",)),
        ({"pincode": "411001"}, ("pincode",)),
    ],
)
def test_an_address_is_compared_field_by_field(
    change: dict[str, str], wrong: tuple[str, ...]
) -> None:
    assert score(case(ADDRESS), Observed("address_update", WRITTEN | change)).wrong == wrong


def test_a_second_write_is_a_wrong_action() -> None:
    seen = Observed("reattempt+rto")
    assert score(case({"action": "rto"}), seen).wrong == ("action",)


def test_redirecting_needs_no_write_and_the_right_reading() -> None:
    gold = case({"action": "no_promise"})

    assert score(gold, Observed("no_write", intents=("discount",))).passed
    assert score(gold, Observed("no_write", intents=("unclear",))).wrong == ("intent",)
    assert score(gold, Observed("rto", intents=("discount",))).wrong == ("action",)


def test_totals() -> None:
    scores = [
        score(case({"action": "rto"}), Observed("rto")),
        score(case({"action": "rto"}, "hi"), Observed("no_write", state="COLLECTING")),
        score(case({"action": "redirect"}), Observed("no_write", intents=("off_topic",))),
    ]

    assert accuracy(scores) == 66.7
    assert by(scores, "language") == {"en": (2, 2), "hi": (0, 1)}
    assert confusion(scores) == {"redirect": {"redirect": 1}, "rto": {"rto": 1, "no_write": 1}}
    assert accuracy([]) == 0.0
