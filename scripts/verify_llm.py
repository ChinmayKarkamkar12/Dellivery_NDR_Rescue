"""Check the LLM router against the real providers: latency, failover, accuracy and cost.

Uses the sample conversations in data/ (git-ignored) as customer messages, masked exactly as in
production. Every attempt is stored in llm_calls. Prints numbers only, never message text.

    uv run --env-file .env python scripts/verify_llm.py --calls 100
    uv run --env-file .env python scripts/verify_llm.py --calls 5 --bad-key-first
    uv run --env-file .env python scripts/verify_llm.py --calls 10 --provider openrouter

Free tiers are small: Gemini's limits are per project and OpenRouter's free models allow 50
requests a day, so keep --calls modest and --rpm low.
"""

import argparse
import asyncio
import json
import random
import statistics
import sys
import time
import uuid
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent import rules  # noqa: E402
from app.agent.extraction import Extraction, Extractor  # noqa: E402
from app.agent.intents import Intent  # noqa: E402
from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.core.logging import configure_logging  # noqa: E402
from app.core.redis import create_redis  # noqa: E402
from app.core.settings import Environment, LogLevel, get_settings  # noqa: E402
from app.db.enums import ReasonCode  # noqa: E402
from app.db.repositories import LlmCallRepository  # noqa: E402
from app.llm.factory import build_router  # noqa: E402
from app.llm.pool import pool_keys  # noqa: E402
from app.llm.types import CallRecord, CallStatus  # noqa: E402

SAMPLES = ROOT / "data" / "sample_conversations.jsonl"
GOLD_INTENT = {
    "reattempt": Intent.REATTEMPT,
    "address_update": Intent.ADDRESS_UPDATE,
    "prepaid": Intent.PREPAID,
    "rto": Intent.RTO,
    "redirect": Intent.OFF_TOPIC,
    "no_promise": Intent.DISCOUNT,
}


def load_cases(count: int, seed: int) -> list[dict[str, Any]]:
    """First messages that would go to the LLM, spread across actions and languages."""
    rows = [json.loads(line) for line in SAMPLES.read_text(encoding="utf-8").splitlines()]
    cases = [
        row
        for row in rows
        if row["gold"]["action"] in GOLD_INTENT
        and row["customer_turns"]
        and not rules.read(row["customer_turns"][0]).confident
    ]
    random.Random(seed).shuffle(cases)  # noqa: S311 - a sample order, not a secret
    return [cases[i % len(cases)] for i in range(count)]


def correct(case: dict[str, Any], result: Extraction) -> bool:
    gold = case["gold"]
    if result.intent is not GOLD_INTENT[gold["action"]]:
        return False
    if gold["action"] == "reattempt":
        return bool(result.day_offset == gold["day_offset"] and result.slot == gold["slot"])
    return True


def percentile(values: list[int], share: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


async def verify(calls: int, rpm: float, bad_key_first: bool, provider: str | None) -> None:
    settings = get_settings()
    if settings.env is not Environment.LOCAL:
        sys.exit("Run this locally.")
    if provider == "openrouter":
        settings = settings.model_copy(update={"gemini_api_keys": None})
    elif provider == "gemini":
        settings = settings.model_copy(update={"openrouter_api_keys": None})
    configure_logging(LogLevel.WARNING)

    redis = create_redis(settings)
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    # A random, well-formed but invalid key: Gemini rejects it with API_KEY_INVALID.
    bad = pool_keys("gemini", [f"AIzaSy{uuid.uuid4().hex}{uuid.uuid4().hex[:3]}"])
    cases = load_cases(calls, seed=7)

    records: list[CallRecord] = []
    request_latency: list[int] = []
    sources: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    gap = 60 / rpm
    async with httpx.AsyncClient() as client:
        router = build_router(settings, redis, client, extra_keys=bad if bad_key_first else None)
        extractor = Extractor(router)
        for i, case in enumerate(cases):
            started = time.monotonic()
            result = await extractor.extract(
                case["customer_turns"][0], reason=ReasonCode(case["reason_code"])
            )
            sources[result.source] += 1
            if result.completion is not None:
                records.extend(result.completion.calls)
                request_latency.append(result.completion.latency_ms)
                async with sessions.begin() as session:
                    await LlmCallRepository(session).add(result.completion.calls)
            key = f"{case['language']}"
            totals[key] += 1
            hits[key] += correct(case, result)
            status = (
                ",".join(c.status.value for c in result.completion.calls)
                if (result.completion)
                else "-"
            )
            print(f"{i + 1:3}/{calls} {result.source:15} {status}", flush=True)
            await asyncio.sleep(max(0.0, gap - (time.monotonic() - started)))

    if bad_key_first:
        await redis.delete(f"llm:key:{bad[0].key_id}")  # don't leave the test key in the pool
    await redis.aclose()
    await engine.dispose()
    report(records, request_latency, sources, hits, totals)


def report(
    records: list[CallRecord],
    request_latency: list[int],
    sources: Counter[str],
    hits: Counter[str],
    totals: Counter[str],
) -> None:
    print("\nAttempts by provider and status:")
    by_status = Counter((r.provider, r.status.value) for r in records)
    for (provider, status), count in sorted(by_status.items()):
        print(f"  {provider:10} {status:16} {count}")

    print("\nLatency of successful attempts (ms):")
    ok: defaultdict[str, list[int]] = defaultdict(list)
    for r in records:
        if r.status is CallStatus.OK:
            ok[f"{r.provider} {r.model}"].append(r.latency_ms)
    for name, values in sorted(ok.items()):
        print(
            f"  {name:55} n={len(values):3} p50={percentile(values, 0.5):5} "
            f"p95={percentile(values, 0.95):5} max={max(values):5}"
        )
    if request_latency:
        print(
            f"  whole request (incl. failover): n={len(request_latency)} "
            f"p50={percentile(request_latency, 0.5)} p95={percentile(request_latency, 0.95)}"
        )

    requests: defaultdict[uuid.UUID, list[CallRecord]] = defaultdict(list)
    for r in records:
        requests[r.request_id].append(r)
    failed_over = sum(1 for attempts in requests.values() if len(attempts) > 1)
    print(f"\nRequests: {len(requests)}, needed more than one attempt: {failed_over}")
    print(f"Answered by: {dict(sources)}")

    served = [r for r in records if r.status is CallStatus.OK]
    if served:
        tokens_in = statistics.mean(r.input_tokens or 0 for r in served)
        tokens_out = statistics.mean(r.output_tokens or 0 for r in served)
        cost = sum((r.cost_usd or Decimal(0) for r in served), Decimal(0))
        print(f"Tokens per call: {tokens_in:.0f} in, {tokens_out:.0f} out")
        print(f"List-price cost per 1,000 calls: ${cost / len(served) * 1000:.4f}")

    print("\nCorrect (intent, plus day and slot for reattempts) by language:")
    for language in sorted(totals):
        print(f"  {language:9} {hits[language]:3}/{totals[language]:3}")
    print(f"  {'all':9} {sum(hits.values()):3}/{sum(totals.values()):3}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--calls", type=int, default=100)
    parser.add_argument("--rpm", type=float, default=10, help="requests per minute")
    parser.add_argument("--bad-key-first", action="store_true")
    parser.add_argument("--provider", choices=["gemini", "openrouter"])
    args = parser.parse_args()
    asyncio.run(verify(args.calls, args.rpm, args.bad_key_first, args.provider))


if __name__ == "__main__":
    main()
