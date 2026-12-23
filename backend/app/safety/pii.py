"""Masks personal details before text reaches an LLM or a log, and puts them back afterwards.

`mask` swaps each detail for a token such as `<PHONE_1>` or `<ADDR_1>`. The same value keeps
the same token for the whole conversation, so an LLM can refer to it, and `unmask` restores
it in the outgoing message only. Tokens live in a per-conversation vault in Redis, encrypted.

Over-masking is the safe failure: a hidden word costs the LLM a little context, a leaked
address can't be taken back.
"""

import re
import unicodedata
import uuid
from dataclasses import dataclass, field

from redis.asyncio import Redis

from app.core.security import PiiCipher

# Indian mobile numbers, with or without +91/0 and with any spacing or dashes.
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|\(?0\)?[\s-]?)?[6-9](?:[\s-]?\d){9}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# "name at gmail dot com" and similar.
SPELLED_EMAIL = re.compile(
    r"[\w.+-]+\s*(?:\[at\]|\(at\)|\bat\b)\s*[\w-]+\s*(?:\[dot\]|\(dot\)|\bdot\b)\s*[a-z]{2,}",
    re.IGNORECASE,
)
LONG_NUMBER = re.compile(r"(?<!\d)\d{5,}(?!\d)")  # pincodes, account and card numbers
_CARD_OR_ACCOUNT = re.compile(r"(?<!\d)\d{11,19}(?!\d)")  # logs keep AWBs and pincodes
TOKEN = re.compile(r"<(PHONE|EMAIL|NAME|ADDR|NUM)_(\d+)>")

_ADDRESS_WORD = re.compile(
    r"\b(?:flat|house|h\.? ?no|plot|block|sector|lane|road|rd|street|st|nagar|colony|"
    r"apartments?|apts?|society|tower|floor|cross|main|layout|extension|phase|village|"
    r"lines|marg|chowk|gali|enclave|vihar|puram|bagh|ganj|salai|door|shop|building|bldg|"
    r"near|landmark|opp(?:osite)?|behind)\b|"
    r"\w+(?:nagar|puram|pet|palya|halli|abad|ganj|wadi)\b|ke paas|ke pass|"
    r"के पास|नगर|मार्ग|गली|कॉलोनी|सेक्टर|फ्लैट|मकान|रोड|चौक|मोहल्ला|"
    r"அருகில்|அருகே|தெரு|நகர்|சாலை|வீடு|காலனி",
    re.IGNORECASE,
)
_HOUSE_NUMBER = re.compile(r"\b(?:[a-z]-?\d+|\d+[a-z]|#\s?\d+|no\.?\s?\d+)\b", re.IGNORECASE)
_PIN_WITH_NUMBER = re.compile(
    r"(?:\bpin(?: ?code)?\b|पिन|பின்கோடு).*(?:\d|<NUM_\d+>)", re.IGNORECASE
)
# A message with no commas is one part, where "6pm" or "24th" must not count as a house
# number. These shapes do.
_LONE_HOUSE = re.compile(
    r"\b(?:[a-z]-\d+|(?:flat|house|plot|door|h\.? ?no\.?)\s*(?:no\.?\s*)?\d+)", re.IGNORECASE
)
_SLASH_NUMBER = re.compile(r"(?<![\d/])\d+/\d+(?![\d/])")  # an address only beside a street word
_LANDMARK_PHRASE = re.compile(
    r"^\s*(?:near|opp(?:osite)?\.?|behind|next to|landmark\s*:?)\s+\S.*$|"
    r"^.*\S\s+(?:ke paas|ke pass|के पास|அருகில்|அருகே)(?:\s+(?:hai|है))?[\s.।]*$",
    re.IGNORECASE,
)
_SHORT_NUMBER = re.compile(r"^\s*\d{1,4}\s*$")
_VAULT_TTL_S = 30 * 24 * 3600


def ascii_digits(text: str) -> str:
    """Devanagari, Tamil and other digits as 0-9, so number patterns see them."""
    return "".join(
        str(unicodedata.digit(char)) if char.isdigit() and not char.isascii() else char
        for char in text
    )


@dataclass(frozen=True)
class KnownPii:
    """Details we already hold for this customer, masked wherever they appear."""

    name: str | None = None
    phone: str | None = None
    address_parts: tuple[str, ...] = ()  # line1, landmark: each masked as a whole


@dataclass
class Vault:
    """token -> value for one conversation."""

    tokens: dict[str, str] = field(default_factory=dict)

    def token_for(self, kind: str, value: str) -> str:
        key = value.strip().casefold()
        for token, existing in self.tokens.items():
            if token.startswith(f"<{kind}_") and existing.strip().casefold() == key:
                return token
        number = sum(1 for token in self.tokens if token.startswith(f"<{kind}_")) + 1
        token = f"<{kind}_{number}>"
        self.tokens[token] = value.strip()
        return token


def _replace(pattern: re.Pattern[str], kind: str, text: str, vault: Vault) -> str:
    return pattern.sub(lambda match: vault.token_for(kind, match.group(0)), text)


def _replace_literal(value: str, kind: str, text: str, vault: Vault) -> str:
    if len(value.strip()) < 3:
        return text
    pattern = re.compile(rf"(?<!\w){re.escape(value.strip())}(?!\w)", re.IGNORECASE)
    return _replace(pattern, kind, text, vault)


def _looks_like_address(part: str) -> bool:
    if _PIN_WITH_NUMBER.search(part):
        return True
    without_tokens = TOKEN.sub(" ", part)
    return bool(_ADDRESS_WORD.search(without_tokens) or _HOUSE_NUMBER.search(without_tokens))


_SEPARATOR = re.compile(r"(,|:|;|।|\.\s)")


def _mask_address_parts(text: str, vault: Vault) -> str:
    """Mask the run of parts from the first address-shaped one to the last.

    Parts are split on commas, colons and sentence ends. Everything inside the run goes,
    so locality and city names are hidden without needing a list of them.
    """
    pieces = _SEPARATOR.split(text)
    parts = pieces[0::2]  # the separators sit at odd positions
    if len(parts) == 1:
        lone = text.strip()
        if (
            _LONE_HOUSE.search(lone)
            or (_SLASH_NUMBER.search(lone) and _ADDRESS_WORD.search(lone))
            or _LANDMARK_PHRASE.match(lone)
        ):
            return vault.token_for("ADDR", lone)
        return text
    shaped = [i for i, part in enumerate(parts) if _looks_like_address(part)]
    if not shaped:
        return text
    first, last = shaped[0], shaped[-1]
    # A bare house number just before the run ("22, Gandhi Nagar") belongs to it.
    if first > 0 and _SHORT_NUMBER.match(TOKEN.sub(" ", parts[first - 1])):
        first -= 1
    for i in range(first, last + 1):
        part = parts[i]
        if part.strip() and not TOKEN.fullmatch(part.strip()):
            lead = part[: len(part) - len(part.lstrip())]
            parts[i] = lead + vault.token_for("ADDR", part.strip())
    pieces[0::2] = parts
    return "".join(pieces)


def mask(text: str, known: KnownPii | None = None, vault: Vault | None = None) -> str:
    vault = vault if vault is not None else Vault()
    known = known or KnownPii()
    text = ascii_digits(text)
    for part in sorted((p for p in known.address_parts if p), key=len, reverse=True):
        text = _replace_literal(part, "ADDR", text, vault)
    # Emails first: a name inside one would otherwise break the pattern.
    text = _replace(EMAIL, "EMAIL", text, vault)
    text = _replace(SPELLED_EMAIL, "EMAIL", text, vault)
    if known.name:
        text = _replace_literal(known.name, "NAME", text, vault)
        for piece in known.name.split():
            text = _replace_literal(piece, "NAME", text, vault)
    text = _replace(PHONE, "PHONE", text, vault)
    text = _replace(LONG_NUMBER, "NUM", text, vault)
    return _mask_address_parts(text, vault)


def unmask(text: str, vault: Vault) -> str:
    """Put the real values back. A token we never issued is dropped, not shown."""
    return TOKEN.sub(lambda match: vault.tokens.get(match.group(0), ""), text)


def redact(text: str) -> str:
    """For logs: no vault and no known details, just the patterns."""
    text = ascii_digits(text)
    text = EMAIL.sub("<EMAIL>", text)
    text = SPELLED_EMAIL.sub("<EMAIL>", text)
    text = PHONE.sub("<PHONE>", text)
    return _CARD_OR_ACCOUNT.sub("<NUMBER>", text)


class PiiVault:
    """Stores each conversation's tokens in Redis, encrypted, for 30 days."""

    def __init__(self, redis: Redis, cipher: PiiCipher) -> None:
        self._redis = redis
        self._cipher = cipher

    def _key(self, conversation_id: uuid.UUID) -> str:
        return f"pii:vault:{conversation_id}"

    async def load(self, conversation_id: uuid.UUID) -> Vault:
        stored = await self._redis.hgetall(self._key(conversation_id))
        return Vault({str(k): self._cipher.decrypt(str(v)) for k, v in stored.items()})

    async def save(self, conversation_id: uuid.UUID, vault: Vault) -> None:
        if not vault.tokens:
            return
        key = self._key(conversation_id)
        async with self._redis.pipeline(transaction=True) as pipe:
            for token, value in vault.tokens.items():
                pipe.hset(key, token, self._cipher.encrypt(value))
            pipe.expire(key, _VAULT_TTL_S)
            await pipe.execute()
