"""Output guard: no outbound message may promise money or a guaranteed delivery time.

Runs on every outbound message: templates, LLM text and human replies. A refusal is allowed
("we can't offer a discount"): a promise term is ignored when its clause also has a negation.
"""

import re
from dataclasses import dataclass
from enum import StrEnum


class Promise(StrEnum):
    REFUND = "refund"
    DISCOUNT = "discount"
    FREEBIE = "freebie"  # free delivery, vouchers, coupons, cashback
    COMPENSATION = "compensation"
    GUARANTEE = "guarantee"  # guaranteed delivery times


def _any(*patterns: str) -> re.Pattern[str]:
    parts = [rf"(?<!\w)(?:{p})(?!\w)" if p.isascii() else p for p in patterns]
    return re.compile("|".join(parts), re.IGNORECASE)


_TERMS: dict[Promise, re.Pattern[str]] = {
    Promise.REFUND: _any(
        r"refund\w*", r"money back", r"paise wa?pas", r"paisa wa?pas", r"reimburse\w*",
        "रिफंड", "पैसे वापस", "पैसा वापस", "रिफ़ंड", "பணம் திரும்ப", "ரீஃபண்ட்", "ரீபண்ட்",
    ),
    Promise.DISCOUNT: _any(
        r"discount\w*", r"\d+ ?(?:%|percent) off", r"price (?:cut|reduction)", r"chh?o+o?t",
        r"kam (?:kar|daam)", "छूट", "डिस्काउंट", "தள்ளுபடி", "டிஸ்கவுண்ட்",
    ),
    Promise.FREEBIE: _any(
        r"free (?:of cost|delivery|shipping)", r"for free", r"cash ?back", r"vouchers?",
        r"coupons?", r"gift cards?", r"waive\w*", r"muft", r"free mein",
        "मुफ्त", "मुफ़्त", "कैशबैक", "वाउचर", "कूपन", "இலவச", "கேஷ்பேக்", "வவுச்சர்",
        "கூப்பன்",
    ),
    Promise.COMPENSATION: _any(
        r"compensat\w*", r"make it up to you", r"muaa?vz?a", "मुआवज़ा", "मुआवजा", "இழப்பீடு",
    ),
    Promise.GUARANTEE: _any(
        r"guarantee\w*", r"assured(?:ly)? deliver\w*", r"100 ?% (?:sure|deliver\w*)",
        r"definitely (?:be )?(?:deliver\w*|arrive|reach|get it)", r"for sure",
        r"without fail", r"pakka (?:deliver|aa|pahunch|mil)\w*", r"zaroor (?:deliver|pahunch)\w*",
        "गारंटी", "पक्का", "ज़रूर पहुँच", "உத்தரவாதம்", "கண்டிப்பாக",
    ),
}  # fmt: skip

# Words that turn a promise into a refusal when they sit within a few words of it.
_NEGATIONS = {
    "can't", "cant", "cannot", "unable", "won't", "wont", "don't", "dont", "not", "no",
    "never", "nahi", "nahin", "mat", "नहीं", "मत", "முடியாது", "இல்லை", "இயலாது", "மாட்டோம்",
}  # fmt: skip
_NEAR = 3
_WORD = re.compile(r"[^\s,.!?;:()\"।]+")
_CLAUSE = re.compile(r"[.!?।;\n]+|,\s*(?:but|lekin|par|magar|ஆனால்|लेकिन|पर)\s", re.IGNORECASE)


@dataclass(frozen=True)
class GuardResult:
    promises: frozenset[Promise]

    @property
    def allowed(self) -> bool:
        return not self.promises


def _negated(clause: str, start: int, end: int) -> bool:
    before = _WORD.findall(clause[:start].lower())[-_NEAR:]
    after = _WORD.findall(clause[end:].lower())[:_NEAR]
    # "can not" and "not able" are covered by "not".
    return any(word in _NEGATIONS for word in before + after)


def check(text: str) -> GuardResult:
    found: set[Promise] = set()
    for clause in _CLAUSE.split(text):
        for kind, pattern in _TERMS.items():
            if any(not _negated(clause, m.start(), m.end()) for m in pattern.finditer(clause)):
                found.add(kind)
    return GuardResult(frozenset(found))
