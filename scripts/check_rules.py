"""Accuracy of the rules-only reading against the client's sample conversations.

    uv run python scripts/check_rules.py [--show-misses]

Reads data/sample_conversations.jsonl (git-ignored). Prints counts only, no message text,
unless --show-misses is given.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.intents import Intent  # noqa: E402
from app.agent.rules import read  # noqa: E402

SAMPLES = ROOT / "data" / "sample_conversations.jsonl"
# Gold actions that the safety pre-checks own (STOP, abuse) or that have no text.
NOT_RULES = {"opt_out", "close_politely", "no_reply"}
GOLD_INTENT = {
    "reattempt": Intent.REATTEMPT,
    "address_update": Intent.ADDRESS_UPDATE,
    "prepaid": Intent.PREPAID,
    "rto": Intent.RTO,
    "redirect": Intent.OFF_TOPIC,
    "no_promise": Intent.DISCOUNT,
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--show-misses", action="store_true")
    args = parser.parse_args()
    rows = [json.loads(line) for line in SAMPLES.read_text(encoding="utf-8").splitlines()]
    totals: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    for row in rows:
        gold, turns = row["gold"], row["customer_turns"]
        if gold["action"] in NOT_RULES or not turns:
            continue
        key = f"{gold['action']}/{row['language']}"
        first = read(turns[0])
        checks = [first.intent is GOLD_INTENT[gold["action"]]]
        if gold["action"] == "reattempt":
            checks += [first.day_offset == gold["day_offset"], first.slot == gold["slot"]]
        if gold["action"] == "address_update":
            checks += [
                first.address_line1 == gold["line1"],
                first.landmark == gold["landmark"],
                first.pincode == (gold["must_reject_pincode"] or gold["pincode"]),
            ]
            if gold["must_reject_pincode"]:
                fix = read(turns[1])
                checks += [fix.pincode == gold["pincode"], fix.confident]
        if len(turns) > 1:
            last = read(turns[-1])
            checks.append(last.intent is Intent.CONFIRM_YES and last.confident)
        totals[key] += 1
        if all(checks):
            hits[key] += 1
        elif args.show_misses:
            print("MISS", key, checks, turns, first)
    for key in sorted(totals):
        print(f"{key:28} {hits[key]:3}/{totals[key]:3}")
    print(f"{'all':28} {sum(hits.values()):3}/{sum(totals.values()):3}")


if __name__ == "__main__":
    main()
