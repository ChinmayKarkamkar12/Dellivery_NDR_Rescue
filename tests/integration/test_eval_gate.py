"""Fails the build if the agent gets noticeably fewer of the gate conversations right.

The baseline is in evals/baseline.json. Raise it when accuracy improves; lower it only with a
reason in the commit message.
"""

import asyncio
import json
from pathlib import Path

from evals.harness import load_cases, replay
from evals.sandbox import sandbox_settings
from evals.scorer import accuracy

EVALS = Path(__file__).resolve().parents[2] / "evals"
ALLOWED_DROP = 3.0  # points


def test_accuracy_has_not_dropped() -> None:
    cases = load_cases(EVALS / "cases" / "ci.jsonl")
    baseline = json.loads((EVALS / "baseline.json").read_text(encoding="utf-8"))["ci.jsonl"]

    with sandbox_settings() as settings:
        run = asyncio.run(replay(cases, settings))

    missed = [(s.case_id, s.got, s.wrong) for s in run.scores if not s.passed]
    assert accuracy(run.scores) >= baseline - ALLOWED_DROP, missed
    assert run.llm_calls == 0  # the gate is free and repeatable
