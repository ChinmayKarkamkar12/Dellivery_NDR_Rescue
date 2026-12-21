"""Profile the pilot pack in data/. Prints aggregates only, never customer details.

Run: uv run python scripts/profile_pack.py
"""

import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[1] / "data"


def load(name: str) -> list[dict[str, Any]]:
    with (DATA / name).open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def show(title: str, values: Iterable[Any]) -> None:
    counts = Counter(str(value) for value in values)
    total = sum(counts.values())
    print(f"\n{title} (n={total})")
    for value, count in counts.most_common(20):
        print(f"  {value:<32} {count:>5}  {count / total:6.1%}")


def profile_events(events: list[dict[str, Any]]) -> None:
    show("NDR reason", (e["reason_code"] for e in events))
    show("Brand", (e["brand"] for e in events))
    show("Attempt", (e["attempt_no"] for e in events))
    show("Payment mode", (e["payment_mode"] for e in events))
    show("Preferred language", (e["customer"]["preferred_language"] for e in events))
    show("City", (e["address"]["city"] for e in events))
    show("Event fields", (",".join(sorted(e)) for e in events))

    print("\nData quality")
    print("  duplicate ndr_id:", len(events) - len({e["ndr_id"] for e in events}))
    print("  duplicate awb:", len(events) - len({e["awb"] for e in events}))
    print("  repeated phones:", len(events) - len({e["customer"]["phone"] for e in events}))
    bad_pin = [e for e in events if not re.fullmatch(r"[1-9]\d{5}", str(e["address"]["pincode"]))]
    bad_phone = [e for e in events if not re.fullmatch(r"[6-9]\d{9}", str(e["customer"]["phone"]))]
    print("  malformed pincodes:", len(bad_pin))
    print("  malformed phones:", len(bad_phone))
    print("  attempted_at:", *(f(e["attempted_at"] for e in events) for f in (min, max)))
    cod = sorted(e["cod_amount"] for e in events if e["payment_mode"] == "COD")
    print("  COD min/median/max:", cod[0], cod[len(cod) // 2], cod[-1])


def profile_conversations(conversations: list[dict[str, Any]]) -> None:
    show("Conversation language", (c["language"] for c in conversations))
    show("Conversation reason", (c["reason_code"] for c in conversations))
    show("Gold action", (c["gold"]["action"] for c in conversations))
    show(
        "Reason -> action", (f"{c['reason_code']} -> {c['gold']['action']}" for c in conversations)
    )
    show("Customer turns", (len(c["customer_turns"]) for c in conversations))
    show(
        "Gold shape",
        (f"{c['gold']['action']}: {','.join(sorted(c['gold']))}" for c in conversations),
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    profile_events(load("ndr_events.jsonl"))
    profile_conversations(load("sample_conversations.jsonl"))
