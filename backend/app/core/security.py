"""Encryption and lookup hashes for personal data and API keys."""

import base64
import binascii
import hashlib
import hmac
import re
import uuid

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


class ChatLinks:
    """Unguessable chat links. AWBs are guessable, so a chat is opened only by a signed token
    for its conversation id. Signed with the PII hash key, under its own purpose."""

    _PURPOSE = b"chat-link:v1:"

    def __init__(self, key: str) -> None:
        self._key = key.encode()

    @classmethod
    def from_settings(cls, settings: Settings) -> "ChatLinks":
        return cls(settings.pii_hash_key.get_secret_value())

    def token(self, conversation_id: uuid.UUID) -> str:
        return f"{_b64(conversation_id.bytes)}.{_b64(self._sign(conversation_id))}"

    def conversation(self, token: str) -> uuid.UUID | None:
        """The conversation this token opens, or None for anything forged or malformed."""
        head, _, signature = token.partition(".")
        try:
            conversation_id = uuid.UUID(bytes=_unb64(head))
            given = _unb64(signature)
        except (ValueError, binascii.Error):
            return None
        if not hmac.compare_digest(given, self._sign(conversation_id)):
            return None
        return conversation_id

    def _sign(self, conversation_id: uuid.UUID) -> bytes:
        return hmac.new(self._key, self._PURPOSE + conversation_id.bytes, hashlib.sha256).digest()[
            :16
        ]


class ConsoleSessions:
    """The signed value of the console's login cookie: who, and until when."""

    _PURPOSE = b"console-session:v1:"

    def __init__(self, key: str) -> None:
        self._key = key.encode()

    @classmethod
    def from_settings(cls, settings: Settings) -> "ConsoleSessions":
        # The password is part of the key, so changing it signs everyone out.
        password = settings.console_password
        secret = password.get_secret_value() if password else ""
        return cls(f"{settings.pii_hash_key.get_secret_value()}:{secret}")

    def token(self, user: str, expires_at: int) -> str:
        body = f"{expires_at}:{user}".encode()
        return f"{_b64(body)}.{_b64(self._sign(body))}"

    def user(self, token: str, now: int) -> str | None:
        """The signed-in user, or None for anything forged, malformed or expired."""
        head, _, signature = token.partition(".")
        try:
            body = _unb64(head, limit=200)
            given = _unb64(signature)
            expires_at, _, user = body.decode().partition(":")
            expired = int(expires_at) <= now
        except (ValueError, binascii.Error):
            return None
        if expired or not user or not hmac.compare_digest(given, self._sign(body)):
            return None
        return user

    def _sign(self, body: bytes) -> bytes:
        return hmac.new(self._key, self._PURPOSE + body, hashlib.sha256).digest()[:16]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str, limit: int = 64) -> bytes:
    if not text or len(text) > limit:
        raise ValueError("bad token part")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
