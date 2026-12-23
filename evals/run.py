"""Replay conversations through the agent and report accuracy, latency, calls and cost.

    uv run python -m evals.run                      # the committed cases (ci and hard)
    uv run python -m evals.run --cases data/sample_conversations.jsonl --show-misses
    uv run --env-file .env python -m evals.run --cases evals/cases/hard.jsonl --llm

Needs Postgres and Redis. Never calls the real TMS; calls a real LLM only with --llm.
"""

import argparse
import asyncio
import statistics
import sys
from collections.abc import Sequence
from pathlib import Path

from evals.harness import Run, load_cases, replay
from evals.sandbox import sandbox_settings
from evals.scorer import accuracy, by, confusion

ROOT = Path(__file__).resolve().parent
DEFAULT = [ROOT / "cases" / "ci.jsonl", ROOT / "cases" / "hard.jsonl"]


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))] if ordered else 0.0


def markdown(name: str, run: Run) -> str:
    lines = [
        f"## {name}",
        "",
        f"**{accuracy(run.scores)}% of {len(run.scores)} conversations** ended as they should "
        f"({sum(s.passed for s in run.scores)} passed).",
        "",
    ]
    for title, key in (("Language", "language"), ("NDR reason", "reason_code"),
                       ("Expected outcome", "expected")):  # fmt: skip
        lines += [f"| {title} | Passed | Of | Accuracy |", "|---|---|---|---|"]
        lines += [
            f"| {label} | {passed} | {total} | {100 * passed / total:.0f}% |"
            for label, (passed, total) in by(run.scores, key).items()
        ]
        lines.append("")
    table = confusion(run.scores)
    lines += ["Confusion (expected: what happened):", ""]
    lines += [
        f"- {expected}: " + ", ".join(f"{got} {n}" for got, n in found.most_common())
        for expected, found in table.items()
    ]
    cost = run.cost
    per_rescue = "n/a" if cost.per_rescue_inr is None else f"₹{cost.per_rescue_inr}"
    lines += [
        "",
        f"- Turn time (app and fake TMS in one process): p50 {statistics.median(run.turn_ms):.0f} "
        f"ms, p95 {percentile(run.turn_ms, 0.95):.0f} ms over {len(run.turn_ms)} turns",
        f"- LLM requests per conversation: {run.llm_requests / len(run.scores):.2f} "
        f"({run.llm_requests} requests, {run.llm_calls} attempts)",
        f"- Messages read by: the model {run.readings['llm']}, rules alone "
        f"{run.readings['rules']}, rules because the model failed {run.readings['rules_fallback']}",
        f"- Cost per rescued shipment: **{per_rescue}** (model ₹{cost.llm_inr}, {cost.messages} "
        f"messages ₹{cost.messaging_inr}, {run.numbers.rescued} rescued)",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, nargs="+", default=DEFAULT)
    parser.add_argument("--llm", action="store_true", help="use the live model")
    parser.add_argument("--gap", type=float, default=0.0, help="seconds between messages")
    parser.add_argument("--show-misses", action="store_true", help="prints case ids only")
    parser.add_argument("--report", type=Path, help="write the markdown here too")
    args = parser.parse_args()
    # Windows consoles default to cp1252, which has no rupee sign.
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sections = []
    for path in args.cases:
        cases = load_cases(path)
        with sandbox_settings(llm=args.llm) as settings:
            run = asyncio.run(replay(cases, settings, args.gap))
        reader = "rules and live LLM" if args.llm else "rules only"
        sections.append(markdown(f"{path.name} ({reader})", run))
        print(sections[-1])
        if args.show_misses:
            for item in run.scores:
                if not item.passed:
                    print(f"miss {item.case_id} [{item.language}] expected {item.expected}, "
                          f"got {item.got}; wrong: {', '.join(item.wrong)}")  # fmt: skip
    if args.report:
        args.report.write_text("\n".join(sections), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
