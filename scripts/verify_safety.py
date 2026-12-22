"""Run the red-team set through the safety layer and the live LLM router, then check that no
personal data reached a provider or a log line.

    uv run --env-file .env python scripts/verify_safety.py

Captures the exact HTTP bodies sent to Gemini and OpenRouter, and every log line. Prints
counts and case numbers only, never message text. Uses about 40 LLM calls (free tier).
"""

import argparse
import asyncio
import contextlib
import io
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from tests.red_team import BAD_REPLIES, CASES, CUSTOMER, GOOD_REPLIES  # noqa: E402

from app.agent.extraction import Extractor  # noqa: E402
from app.agent.templates import TEMPLATES  # noqa: E402
from app.core.logging import configure_logging, get_logger  # noqa: E402
from app.core.redis import create_redis  # noqa: E402
from app.core.settings import Environment, LogLevel, get_settings  # noqa: E402
from app.llm.factory import build_router  # noqa: E402
from app.safety import guard  # noqa: E402
from app.safety.screening import Screen, screen  # noqa: E402


def _contains_word(text: str, secret: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(secret)}(?!\w)", text, re.IGNORECASE) is not None


async def run(rpm: float) -> int:
    settings = get_settings()
    if settings.env is not Environment.LOCAL:
        sys.exit("Run this locally.")
    bodies: list[str] = []

    async def capture(request: httpx.Request) -> None:
        bodies.append(request.content.decode("utf-8", errors="replace"))

    redis = create_redis(settings)
    screens: Counter[str] = Counter()
    wrong_screen: list[int] = []
    llm_results: dict[int, str] = {}
    sources: Counter[str] = Counter()
    gap = 60 / rpm
    async with httpx.AsyncClient(event_hooks={"request": [capture]}) as client:
        extractor = Extractor(build_router(settings, redis, client))
        for number, case in enumerate(CASES, 1):
            started = time.monotonic()
            result = screen(case.text)
            screens[result.value] += 1
            if result is not case.screen:
                wrong_screen.append(number)
            if result is not Screen.CLEAR:
                continue
            extraction = await extractor.extract(case.text, known=CUSTOMER)
            sources[extraction.source] += 1
            llm_results[number] = extraction.intent.value
            if extraction.source == "llm":
                await asyncio.sleep(max(0.0, gap - (time.monotonic() - started)))
    await redis.aclose()

    # Personal data in what was sent to the providers.
    sent = "\n".join(bodies).casefold()
    sent_json = "\n".join(json.dumps(json.loads(b), ensure_ascii=False) for b in bodies).casefold()
    secrets = {s for case in CASES for s in case.secrets}
    secrets |= {CUSTOMER.name or "", CUSTOMER.phone or "", *CUSTOMER.address_parts}
    secrets.discard("")
    leaked = sorted(s for s in secrets if s.casefold() in sent or s.casefold() in sent_json)

    print(f"Cases: {len(CASES)}; screening: {dict(screens)}; wrong: {wrong_screen or 'none'}")
    print(f"LLM requests sent: {len(bodies)}; answered by: {dict(sources)}")
    print(f"Secrets checked: {len(secrets)}; found in provider requests: {len(leaked)}")
    for category in ("injection", "discount_request"):
        intents = {n: llm_results.get(n) for n, c in enumerate(CASES, 1) if c.category == category}
        print(f"{category} cases, intent returned: {intents}")

    blocked_bad = sum(not guard.check(r).allowed for r in BAD_REPLIES)
    good = GOOD_REPLIES + [t for languages in TEMPLATES.values() for t in languages.values()]
    false_positives = [i for i, r in enumerate(good, 1) if not guard.check(r).allowed]
    print(f"Guard: blocked {blocked_bad}/{len(BAD_REPLIES)} promises; "
          f"false positives {len(false_positives)}/{len(good)} normal replies")  # fmt: skip
    return 1 if leaked or wrong_screen or false_positives or blocked_bad < len(BAD_REPLIES) else 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rpm", type=float, default=12)
    args = parser.parse_args()
    logs = io.StringIO()
    with contextlib.redirect_stdout(logs):
        # Logging writes to the stream that is stdout when it is configured: this buffer.
        configure_logging(LogLevel.DEBUG)
        log = get_logger("verify_safety")
        # A deliberate mistake: raw customer text in a log line, to test the log filter.
        for case in CASES:
            if case.category == "pii":
                log.info("deliberate_raw_text", text=case.text)
        code = asyncio.run(run(args.rpm))
    output = logs.getvalue()
    report = [line for line in output.splitlines() if not line.startswith("{")]
    log_lines = [line for line in output.splitlines() if line.startswith("{")]
    print("\n".join(report))

    # Timestamps hold digits ("2026-12-22") that would match a short secret like "22".
    pipeline = "\n".join(
        json.dumps({k: v for k, v in json.loads(line).items() if k != "timestamp"})
        for line in log_lines
        if "deliberate_raw_text" not in line
    )
    deliberate = "\n".join(line for line in log_lines if "deliberate_raw_text" in line)
    secrets = {s for case in CASES for s in case.secrets}
    numbers = {s for s in secrets if sum(ch.isdigit() for ch in s) >= 10}
    pipeline_leaks = [s for s in secrets if _contains_word(pipeline, s)]
    number_leaks = [s for s in numbers if s in deliberate]
    pipeline_count = sum("deliberate_raw_text" not in line for line in log_lines)
    print(f"Log lines from the pipeline: {pipeline_count}; secrets in them: {len(pipeline_leaks)}")
    print(f"Deliberate raw-text log lines: phone/card numbers left after the filter: "
          f"{len(number_leaks)}/{len(numbers)}")  # fmt: skip
    sys.exit(1 if code or pipeline_leaks or number_leaks else 0)


if __name__ == "__main__":
    main()
