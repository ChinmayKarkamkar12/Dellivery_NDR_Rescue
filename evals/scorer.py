"""Compares what the agent did with what a conversation should have ended in.

A case passes only if the action is right and every labelled field of the write is right.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

# Gold actions where the right thing is to write nothing and keep to the delivery, and the
# intent the message must have been read as for that to count.
STEERED = {"redirect": "off_topic", "no_promise": "discount"}


@dataclass(frozen=True)
class Observed:
    """What the agent actually did, read from the TMS, the database and the timeline."""

    # reattempt, address_update, prepaid, rto, opt_out, close_politely, no_reply or no_write
    action: str
    fields: dict[str, Any] = field(default_factory=dict)
    intents: tuple[str, ...] = ()
    state: str = ""


@dataclass(frozen=True)
class Score:
    case_id: str
    language: str
    reason_code: str
    expected: str
    got: str
    wrong: tuple[str, ...]  # what didn't match; empty when the case passed

    @property
    def passed(self) -> bool:
        return not self.wrong


def normalise(text: str) -> str:
    return " ".join(re.sub(r"[.,;:()\-\u2013/]+", " ", text).lower().split())


def _same_address(expected: str, written: str) -> bool:
    """Every word of the expected line is in the written one, and not much else."""
    want, got = normalise(expected).split(), normalise(written).split()
    return not Counter(want) - Counter(got) and len(got) <= len(want) + 2


def score(case: dict[str, Any], seen: Observed) -> Score:
    gold = case["gold"]
    expected = gold["action"]
    wrong: list[str] = []
    if expected in STEERED:
        if seen.action != "no_write":
            wrong.append("action")
        elif STEERED[expected] not in seen.intents:
            wrong.append("intent")
    elif seen.action != expected:
        wrong.append("action")
    elif expected == "reattempt":
        wrong += [k for k in ("day_offset", "slot") if seen.fields.get(k) != gold[k]]
    elif expected == "address_update":
        if not _same_address(gold["line1"], str(seen.fields.get("line1", ""))):
            wrong.append("line1")
        mark, got = normalise(gold["landmark"]), normalise(str(seen.fields.get("landmark", "")))
        if not got or (mark not in got and got not in mark):
            wrong.append("landmark")
        if seen.fields.get("pincode") != gold["pincode"]:
            wrong.append("pincode")
    got_label = seen.action if seen.action != "no_write" else f"no_write:{seen.state}"
    return Score(
        case["conversation_id"], case["language"], case["reason_code"], expected, got_label,
        tuple(wrong),
    )  # fmt: skip


def accuracy(scores: Sequence[Score]) -> float:
    return round(100 * sum(s.passed for s in scores) / len(scores), 1) if scores else 0.0


def by(scores: Sequence[Score], key: str) -> dict[str, tuple[int, int]]:
    """(passed, total) per value of `language`, `reason_code` or `expected`."""
    totals: dict[str, tuple[int, int]] = {}
    for item in scores:
        name = getattr(item, key)
        passed, total = totals.get(name, (0, 0))
        totals[name] = (passed + item.passed, total + 1)
    return dict(sorted(totals.items()))


def confusion(scores: Sequence[Score]) -> dict[str, Counter[str]]:
    """expected action -> what happened instead (or the same), with counts."""
    table: dict[str, Counter[str]] = {}
    for item in scores:
        got = item.got.split(":")[0]
        if item.expected in STEERED and item.passed:
            got = item.expected
        table.setdefault(item.expected, Counter())[got] += 1
    return dict(sorted(table.items()))
