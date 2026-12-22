"""Masker details, the state table, templates and the log filter."""

import json
import logging

import pytest
import structlog

from app.agent.states import TRANSITIONS, IllegalTransition, can_transition, transition
from app.agent.templates import TEMPLATES, Template, render
from app.core.logging import configure_logging, get_logger
from app.core.settings import LogLevel
from app.db.enums import ConversationState as S
from app.db.enums import Language
from app.safety.pii import KnownPii, Vault, ascii_digits, mask, redact, unmask

# Masker


def test_the_same_value_keeps_its_token_across_turns() -> None:
    vault = Vault()
    first = mask("call 9812345678", vault=vault)
    second = mask("again: +91 98123 45678? or 7012345678", vault=vault)
    assert first == "call <PHONE_1>"
    assert "<PHONE_2>" in second  # a different spelling is a different value
    assert second.endswith("<PHONE_3>")
    assert mask("9812345678", vault=vault) == "<PHONE_1>"


def test_unmask_restores_values_and_drops_unknown_tokens() -> None:
    vault = Vault()
    masked = mask("Asha, call 9812345678", KnownPii(name="Asha Verma"), vault)
    assert masked == "<NAME_1>, call <PHONE_1>"
    reply = "Thanks <NAME_1>, we'll call <PHONE_1>, not <PHONE_7>."
    assert unmask(reply, vault) == "Thanks Asha, we'll call 9812345678, not ."


def test_names_match_whole_words_only() -> None:
    known = KnownPii(name="Ram Kumar")
    assert mask("Ram here", known) == "<NAME_1> here"
    assert mask("program shared", known) == "program shared"
    assert mask("RAM KUMAR", known) == "<NAME_1>"


def test_short_name_pieces_are_left_alone() -> None:
    assert mask("A K here", KnownPii(name="A K Rao")) == "A K here"


def test_indic_digits_are_normalised() -> None:
    assert ascii_digits("९८१२ ௯௮") == "9812 98"


def test_plain_messages_are_untouched() -> None:
    for text in ("kal shaam ko bhej do", "Yes, correct", "Haan, kal 10 baje aana", "₹499 ready"):
        assert mask(text) == text


def test_redact_for_logs() -> None:
    assert redact("from 9812345678 / a@b.co / 4111111111111111 / AWB DLV100 / 560038") == (
        "from <PHONE> / <EMAIL> / <NUMBER> / AWB DLV100 / 560038"
    )


# States


def test_opt_out_is_reachable_from_every_state_but_itself() -> None:
    for state in S:
        assert can_transition(state, S.OPTED_OUT) is (state is not S.OPTED_OUT)


def test_illegal_transitions_raise() -> None:
    assert transition(S.CONFIRMING, S.WRITING_BACK) is S.WRITING_BACK
    with pytest.raises(IllegalTransition, match="RESOLVED -> COLLECTING"):
        transition(S.RESOLVED, S.COLLECTING)
    with pytest.raises(IllegalTransition):
        transition(S.NEW, S.WRITING_BACK)


def test_every_state_is_in_the_table_and_opted_out_is_final() -> None:
    assert set(TRANSITIONS) == set(S)
    assert TRANSITIONS[S.OPTED_OUT] == frozenset()


# Templates


def test_every_template_has_all_four_languages() -> None:
    assert set(TEMPLATES) == set(Template)
    for languages in TEMPLATES.values():
        assert set(languages) == set(Language)
        assert all(text.strip() for text in languages.values())


def test_unknown_language_falls_back_to_english() -> None:
    assert render(Template.ABUSE_CLOSE, None) == TEMPLATES[Template.ABUSE_CLOSE][Language.EN]


# Log filter


def test_logs_are_redacted_everywhere(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(LogLevel.INFO)
    log = get_logger("test")
    log.info("customer wrote", text="call 9812345678", nested={"mail": "a@b.co"})
    try:
        raise ValueError("bad number 9812345678")
    except ValueError:
        log.exception("failed")
    logging.getLogger("third.party").warning("contact %s", "+91 98123 45678")

    lines = capsys.readouterr().out.splitlines()
    events = [json.loads(line) for line in lines]
    joined = "\n".join(lines)
    assert "9812345678" not in joined
    assert "98123 45678" not in joined
    assert "a@b.co" not in joined
    assert events[0]["text"] == "call <PHONE>"
    assert events[0]["nested"] == {"mail": "<EMAIL>"}
    assert "<PHONE>" in events[1]["exception"]
    assert events[2]["event"] == "contact <PHONE>"
    structlog.reset_defaults()
