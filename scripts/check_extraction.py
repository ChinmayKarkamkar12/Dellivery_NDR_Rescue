"""Extraction accuracy per language on the held-out set (tests/golden/heldout.py).

    uv run python scripts/check_extraction.py                       # rules only, no network
    uv run --env-file .env python scripts/check_extraction.py --llm  # rules + live LLM

A case is right only if every gold field matches: intent, and for re-attempts the day offset
and slot (or the out-of-hours flag), and for addresses the line, landmark and pincode given.
With --llm, about one LLM call per case that the rules aren't sure of (free tier).
"""

import argparse
import asyncio
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from tests.golden.heldout import CASES, TODAY, Case  # noqa: E402

from app.agent.extraction import Extraction, Extractor  # noqa: E402
from app.core.redis import create_redis  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.db.enums import ReasonCode  # noqa: E402
from app.llm.factory import build_router  # noqa: E402

REASON = {
    "slot": ReasonCode.CUSTOMER_NOT_REACHABLE,
    "address": ReasonCode.ADDRESS_ISSUE,
    "intent": ReasonCode.CUSTOMER_REFUSED,
    "confirm": ReasonCode.CUSTOMER_NOT_REACHABLE,
}


def misses(case: Case, got: Extraction) -> list[str]:
    wrong = []
    if got.intent.value != case.intent:
        wrong.append("intent")
    if case.intent == "reattempt":
        if got.day_offset != case.day:
            wrong.append("day")
        slot = "X" if getattr(got, "out_of_hours", False) else (got.slot and got.slot.value)
        if slot != case.slot:
            wrong.append("slot")
    found = {"line1": got.address_line1, "landmark": got.landmark, "pincode": got.pincode}
    wrong += [f for f, value in case.address.items() if found[f] != value]
    return wrong


async def run(use_llm: bool, rpm: float, show: bool) -> None:
    settings = get_settings() if use_llm else None
    redis = create_redis(settings) if settings else None
    totals: Counter[str] = Counter()
    right: Counter[str] = Counter()
    fields: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    async with httpx.AsyncClient() as client:
        router = build_router(settings, redis, client) if settings and redis else None
        extractor = Extractor(router)
        for number, case in enumerate(CASES, 1):
            started = time.monotonic()
            got = await extractor.extract(case.text, reason=REASON[case.topic], today=TODAY)
            sources[got.source] += 1
            wrong = misses(case, got)
            for key in (case.language, f"topic:{case.topic}", "all"):
                totals[key] += 1
                right[key] += not wrong
            fields.update(f"{case.language}/{field}" for field in wrong)
            if wrong and show:
                print(f"miss {number:3} {case.language:8} {wrong}: {case.text}")
            if got.source == "llm":
                await asyncio.sleep(max(0.0, 60 / rpm - (time.monotonic() - started)))
    if redis:
        await redis.aclose()

    print(f"{'rules + LLM' if use_llm else 'rules only'}: {dict(sources)}")
    for key in sorted(totals, key=lambda k: (k.startswith("topic"), k == "all", k)):
        print(f"  {key:16} {right[key]:3}/{totals[key]:3}  {100 * right[key] / totals[key]:5.1f}%")
    if fields:
        print("  wrong fields:", ", ".join(f"{k} {v}" for k, v in fields.most_common()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--llm", action="store_true")
    parser.add_argument("--rpm", type=float, default=20, help="LLM calls a minute at most")
    parser.add_argument("--show-misses", action="store_true", help="print the missed messages")
    args = parser.parse_args()
    asyncio.run(run(args.llm, args.rpm, args.show_misses))
