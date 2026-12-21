"""Encryption and lookup hashes for personal data and API keys."""

import hashlib
import hmac
import re

from cryptography.fernet import Fernet

from app.core.settings import Settings

_INDIAN_MOBILE = re.compile(r"(?:\+?91|0)?([6-9]\d{9})")


def normalise_phone(phone: str) -> str:
    """Return the 10-digit number, so every way of writing it gives the same hash."""
    match = _INDIAN_MOBILE.fullmatch(re.sub(r"[\s().-]", "", phone))
    if match is None:
        raise ValueError("Not an Indian mobile number")  # never echo the number itself
    return match.group(1)


class PiiCipher:
    def __init__(self, encryption_key: str, hash_key: str) -> None:
        self._fernet = Fernet(encryption_key)
        self._hash_key = hash_key.encode()

    @classmethod
    def from_settings(cls, settings: Settings) -> "PiiCipher":
        return cls(
            settings.pii_encryption_key.get_secret_value(),
            settings.pii_hash_key.get_secret_value(),
        )

    def encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode()

    def phone_hash(self, phone: str) -> str:
        return self._keyed_hash("phone", normalise_phone(phone))

    def api_key_hash(self, api_key: str) -> str:
        return self._keyed_hash("api_key", api_key)

    def _keyed_hash(self, purpose: str, value: str) -> str:
        # Keyed, because a plain SHA-256 of a 10-digit number can be reversed by trying them all.
        message = f"{purpose}:{value}".encode()
        return hmac.new(self._hash_key, message, hashlib.sha256).hexdigest()
