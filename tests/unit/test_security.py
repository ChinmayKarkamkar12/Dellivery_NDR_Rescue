import pytest
from cryptography.fernet import Fernet, InvalidToken

from app.core.security import PiiCipher, normalise_phone


@pytest.mark.parametrize(
    "written",
    ["9876543210", "+919876543210", "+91 98765 43210", "91-9876543210", "09876543210"],
)
def test_every_way_of_writing_a_phone_hashes_the_same(cipher: PiiCipher, written: str) -> None:
    assert normalise_phone(written) == "9876543210"
    assert cipher.phone_hash(written) == cipher.phone_hash("9876543210")


@pytest.mark.parametrize("bad", ["", "12345", "1234567890", "98765432101", "abc"])
def test_invalid_phone_is_rejected_without_echoing_it(bad: str) -> None:
    with pytest.raises(ValueError, match="Not an Indian mobile number") as error:
        normalise_phone(bad)
    assert not bad or bad not in str(error.value)


def test_encryption_round_trips_and_hides_the_text(cipher: PiiCipher) -> None:
    token = cipher.encrypt("नमस्ते, Flat 302")
    assert "302" not in token
    assert token != cipher.encrypt("नमस्ते, Flat 302")
    assert cipher.decrypt(token) == "नमस्ते, Flat 302"


def test_wrong_key_cannot_decrypt(cipher: PiiCipher) -> None:
    other = PiiCipher(Fernet.generate_key().decode(), "x" * 32)
    with pytest.raises(InvalidToken):
        other.decrypt(cipher.encrypt("secret"))


def test_hash_depends_on_the_secret_key(cipher: PiiCipher) -> None:
    other = PiiCipher(Fernet.generate_key().decode(), "x" * 32)
    assert other.phone_hash("9876543210") != cipher.phone_hash("9876543210")
