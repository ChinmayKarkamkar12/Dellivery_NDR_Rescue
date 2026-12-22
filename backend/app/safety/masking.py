"""Masks personal details out of text before it goes to an LLM.

Over-masking is the safe failure: a hidden word costs the LLM a little context, a leaked
address can't be taken back.
"""

import re
from collections.abc import Iterable

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Indian mobile numbers, with or without +91/0 and separators.
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?!\d)")
_LONG_NUMBER = re.compile(r"(?<!\d)\d{5,}(?!\d)")  # pincodes, AWBs, account numbers
_ADDRESS_WORD = re.compile(
    r"\b(?:flat|house|h\.? ?no|plot|block|sector|lane|road|rd|street|st|nagar|colony|"
    r"apartments?|apts?|society|tower|floor|cross|main|layout|extension|phase|village|"
    r"near|landmark|opp(?:osite)?|behind)\b|के पास|ke paas|அருகில்",
    re.IGNORECASE,
)


def mask_pii(text: str, known: Iterable[str | None] = ()) -> str:
    """`known` are details already found by the rules (address line, landmark), masked first."""
    for value in sorted((v for v in known if v), key=len, reverse=True):
        text = text.replace(value, "[ADDRESS]")
    text = _EMAIL.sub("[EMAIL]", text)
    text = PHONE.sub("[PHONE]", text)
    text = _LONG_NUMBER.sub("[NUMBER]", text)
    # Anything still shaped like an address: a comma-separated part with a house number or
    # an address word.
    parts = text.split(",")
    if len(parts) > 1:
        parts = [
            " [ADDRESS]" if re.search(r"\d", part) or _ADDRESS_WORD.search(part) else part
            for part in parts
        ]
        text = ",".join(parts).strip()
    return text
