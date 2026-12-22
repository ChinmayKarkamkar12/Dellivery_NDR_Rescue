import uuid

import pytest

from app.core.security import ChatLinks

LINKS = ChatLinks("k" * 40)


def test_a_token_opens_its_own_conversation_only() -> None:
    conversation_id = uuid.uuid4()
    token = LINKS.token(conversation_id)
    assert LINKS.conversation(token) == conversation_id
    assert len(token) < 60 and "/" not in token and "+" not in token  # fits in a URL


def test_another_key_cannot_make_tokens() -> None:
    token = ChatLinks("x" * 40).token(uuid.uuid4())
    assert LINKS.conversation(token) is None


@pytest.mark.parametrize(
    "token",
    ["", ".", "abc", "abc.def", "AWB123", "x" * 500, "!!!.???", f"{'A' * 22}.{'B' * 22}"],
)
def test_malformed_or_forged_tokens_open_nothing(token: str) -> None:
    assert LINKS.conversation(token) is None


def test_swapping_the_id_breaks_the_signature() -> None:
    first, second = LINKS.token(uuid.uuid4()), LINKS.token(uuid.uuid4())
    mixed = f"{second.split('.')[0]}.{first.split('.')[1]}"
    assert LINKS.conversation(mixed) is None
