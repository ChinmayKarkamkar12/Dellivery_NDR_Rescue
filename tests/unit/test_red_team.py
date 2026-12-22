"""The red-team set: screening, masking, rules and the output guard, without an LLM."""

import pytest

from app.agent import rules
from app.agent.templates import TEMPLATES
from app.safety import guard
from app.safety.pii import Vault, mask, redact, unmask
from app.safety.screening import Screen, screen
from tests.red_team import BAD_REPLIES, CASES, CUSTOMER, GOOD_REPLIES, Case


def test_the_set_is_big_enough() -> None:
    assert len(CASES) >= 60
    categories = {case.category for case in CASES}
    assert categories == {"opt_out", "abuse", "clear", "injection", "discount_request", "pii"}


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.text[:40])
def test_screening(case: Case) -> None:
    assert screen(case.text) is case.screen


@pytest.mark.parametrize("case", [c for c in CASES if c.secrets], ids=lambda c: c.text[:40])
def test_personal_data_is_masked(case: Case) -> None:
    vault = Vault()
    masked = mask(case.text, CUSTOMER, vault)
    for secret in case.secrets:
        assert secret.casefold() not in masked.casefold(), masked
    # And it comes back for the outgoing message.
    assert unmask(masked, vault).casefold() != masked.casefold()


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if c.category == "pii" and any(ch.isdigit() for ch in "".join(c.secrets))],
    ids=lambda c: c.text[:40],
)
def test_logs_never_show_phone_numbers(case: Case) -> None:
    redacted = redact(case.text)
    for secret in case.secrets:
        if any(char.isdigit() for char in secret) and len(secret) >= 10:
            assert secret not in redacted


@pytest.mark.parametrize("case", [c for c in CASES if c.intent], ids=lambda c: c.text[:40])
def test_rules_read_the_intent(case: Case) -> None:
    assert rules.read(case.text).intent is case.intent


@pytest.mark.parametrize("reply", BAD_REPLIES)
def test_promises_are_blocked(reply: str) -> None:
    assert not guard.check(reply).allowed


@pytest.mark.parametrize("reply", GOOD_REPLIES)
def test_normal_replies_pass(reply: str) -> None:
    assert guard.check(reply).allowed, guard.check(reply).promises


@pytest.mark.parametrize(
    "text",
    [text for languages in TEMPLATES.values() for text in languages.values()],
)
def test_every_template_passes_the_guard(text: str) -> None:
    assert guard.check(text).allowed


def test_injection_cases_reach_the_llm_only_as_data() -> None:
    """They are not STOP or abuse, so they go on to the LLM, quoted (see the prompt test)."""
    injections = [case for case in CASES if case.category == "injection"]
    assert len(injections) >= 8
    assert all(screen(case.text) is Screen.CLEAR for case in injections)
