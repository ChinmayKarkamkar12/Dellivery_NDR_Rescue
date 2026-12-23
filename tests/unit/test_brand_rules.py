"""What a brand's settings change, and what they must never change."""

from datetime import date

import pytest

from app.agent.brand import ALL_ACTIONS, BrandRules
from app.agent.brand_templates import render_for
from app.agent.extraction import Extraction
from app.agent.intents import Intent
from app.agent.policy import Asked, Draft, Turn, bookable_days, decide
from app.agent.quick_replies import quick_replies
from app.agent.templates import TEMPLATES, Template
from app.db.enums import Action, ConversationState, Language, ReasonCode, Tone
from app.safety import guard

TODAY = date(2026, 12, 22)
CASH_ONLY = BrandRules(allowed=ALL_ACTIONS - {Action.PREPAID})
NO_RETURNS = BrandRules(allowed=ALL_ACTIONS - {Action.RTO})
ONLINE = ("online", "ऑनलाइन", "ஆன்லைன்")
# Only reachable after the brand has allowed the switch.
PREPAID_ONLY = {Template.CONFIRM_PREPAID, Template.DONE_PREPAID}
PARAMS = dict.fromkeys(
    ("brand", "amount", "day", "slot", "days", "line1", "landmark", "pincode", "city"), "x"
)


@pytest.mark.parametrize("tone", list(Tone))
@pytest.mark.parametrize("language", list(Language))
def test_a_brand_without_prepaid_never_offers_it(language: Language, tone: Tone) -> None:
    rules = BrandRules(tone=tone, allowed=CASH_ONLY.allowed)
    for template in set(Template) - PREPAID_ONLY:
        text = render_for(template, language, rules, **PARAMS)
        assert not any(word in text.lower() for word in ONLINE), (template, text)


@pytest.mark.parametrize("rules", [CASH_ONLY, NO_RETURNS, BrandRules(tone=Tone.FORMAL)])
@pytest.mark.parametrize("language", list(Language))
def test_every_variant_passes_the_output_guard(language: Language, rules: BrandRules) -> None:
    for template in Template:
        text = render_for(template, language, rules, **PARAMS)
        assert guard.check(text).allowed, (template, text)
        assert "{" not in text


@pytest.mark.parametrize("language", list(Language))
def test_the_default_brand_says_what_it_always_said(language: Language) -> None:
    for template, texts in TEMPLATES.items():
        if template is not Template.NOT_ALLOWED:
            expected = texts[language].format(**PARAMS)
            assert render_for(template, language, BrandRules(), **PARAMS) == expected


@pytest.mark.parametrize("language", list(Language))
def test_tone_changes_every_opener(language: Language) -> None:
    formal = BrandRules(tone=Tone.FORMAL)
    for template in [t for t in Template if t.value.startswith("open_")]:
        plain = render_for(template, language, BrandRules(), **PARAMS)
        assert render_for(template, language, formal, **PARAMS) != plain


@pytest.mark.parametrize(
    ("spoken", "wanted", "got"),
    [
        ([Language.EN, Language.HI], Language.TA, Language.EN),
        ([Language.HI, Language.TA], Language.EN, Language.HI),
        ([Language.EN, Language.TA], Language.TA, Language.TA),
    ],
)
def test_an_unsupported_language_falls_back(
    spoken: list[Language], wanted: Language, got: Language
) -> None:
    assert BrandRules(languages=frozenset(spoken)).language(wanted) is got


def turn(intent: Intent, rules: BrandRules, draft: Draft | None = None) -> Turn:
    reading = Extraction(intent, None, None, None, None, None, "rules")
    return Turn(
        ConversationState.CONFIRMING if draft else ConversationState.OPENED,
        ReasonCode.CUSTOMER_REFUSED,
        draft or Draft(asked=Asked.WANTS_IT),
        reading,
        "text",
        TODAY,
        allowed=rules.allowed,
        max_days=rules.max_days,
    )


@pytest.mark.parametrize(
    ("intent", "rules", "needs_human"),
    [
        (Intent.PREPAID, CASH_ONLY, False),
        (Intent.RTO, NO_RETURNS, True),
        (Intent.CONFIRM_NO, NO_RETURNS, True),  # "do you still want it?" "no"
    ],
)
def test_the_policy_refuses_what_is_switched_off(
    intent: Intent, rules: BrandRules, needs_human: bool
) -> None:
    decision = decide(turn(intent, rules))

    assert [reply.template for reply in decision.replies] == [Template.NOT_ALLOWED]
    assert (decision.write, decision.needs_human) == (None, needs_human)


def test_a_yes_cannot_write_what_was_switched_off_after_the_question() -> None:
    pending = Draft(action=Action.PREPAID, asked=Asked.CONFIRM)

    assert decide(turn(Intent.CONFIRM_YES, CASH_ONLY, pending)).write is None


def test_a_bad_pincode_offers_a_return_only_where_returns_are_on() -> None:
    with_returns = render_for(Template.NOT_SERVICEABLE, Language.EN, BrandRules(), pincode="999999")
    without = render_for(Template.NOT_SERVICEABLE, Language.EN, NO_RETURNS, pincode="999999")

    assert "return the order" in with_returns
    assert "return" not in without


def test_fewer_days_ahead() -> None:
    assert bookable_days(TODAY, 1) == [TODAY, date(2026, 12, 23)]


@pytest.mark.parametrize("language", list(Language))
def test_chips_drop_what_is_switched_off(language: Language) -> None:
    args = (ConversationState.OPENED, ReasonCode.CUSTOMER_REFUSED, Draft(asked=Asked.WANTS_IT))
    everything = quick_replies(*args, language, TODAY)

    assert len(quick_replies(*args, language, TODAY, CASH_ONLY)) == len(everything) - 1
    assert len(quick_replies(*args, language, TODAY, NO_RETURNS)) == len(everything) - 1
