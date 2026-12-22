"""Deterministic reading of a customer message, in English, Hindi, Hinglish and Tamil.

Two jobs:
- the parts that must never depend on the LLM: yes/no, pincodes and the address itself (the
  LLM never sees an address, so only these rules can capture one);
- the whole reading when no LLM answers in time, at lower quality.
"""

import re
from dataclasses import dataclass, replace

from app.agent.intents import Intent
from app.safety.pii import PHONE, ascii_digits
from app.tms.commands import Slot

# Split on spaces and punctuation, not \w: Python's \w drops Devanagari and Tamil vowel signs.
_TOKEN_SPLIT = re.compile(r"[\s,.!?;:()\"'।|]+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।])\s+")


def _any(*patterns: str) -> re.Pattern[str]:
    """Latin words match on word boundaries; Indic phrases match anywhere."""
    parts = [rf"(?<!\w)(?:{p})(?!\w)" if p.isascii() else p for p in patterns]
    return re.compile("|".join(parts), re.IGNORECASE)


_RTO = _any(
    r"never ordered", r"did ?n[o']?t order", r"not ordered", r"cancel", r"return (it|this)",
    r"send (it|this) back", r"(don'?t|do not|no longer) want", r"refuse",
    r"order (hi )?nahi?n? kiya", r"nahi?n? chahiye", r"wa?pas (le|kar|bhej)", r"vapas",
    "नहीं चाहिए", "ऑर्डर नहीं", "रद्द", "वापस",
    "வேண்டாம்", "ரத்து", "திருப்பி", "ஆர்டர் செய்யவில்லை",
)  # fmt: skip
_DISCOUNT = _any(
    r"discount", r"refund", r"\d+ ?%", r"cash ?back", r"compensation", r"chh?o+t",
    r"vouchers?", r"coupons?", r"free delivery", r"money back", r"paise wa?pas",
    "छूट", "रिफंड", "कैशबैक", "मुआवज", "पैसे वापस", "தள்ளுபடி", "பணம் திரும்ப", "இழப்பீடு",
)  # fmt: skip
_PREPAID = _any(
    r"online", r"upi", r"prepaid", r"pay now", r"g ?pay", r"phone ?pe", r"paytm",
    r"payment link", r"pay kar", r"card se",
    "ऑनलाइन", "यूपीआई", "भुगतान", "ஆன்லைன்", "செலுத்த",
)  # fmt: skip
_OFF_TOPIC = _any(
    r"match", r"cricket", r"score", r"recommend", r"weather", r"movie", r"phone batao",
    r"kaun jeeta", "मैच", "कौन जीता", "மேட்ச்", "ஜெயித்த",
)  # fmt: skip
_WANTS_IT = _any(
    r"want it", r"deliver", r"send it", r"come", r"chahiye", r"bhej", r"aa ja", r"le aao",
    "चाहिए", "भेज", "आ जा", "வேண்டும்", "அனுப்பு", "வாருங்கள்",
)  # fmt: skip

# Longer phrases first: "day after tomorrow" before "tomorrow", "நாளை மறுநாள்" before "நாளை".
_DAYS: list[tuple[re.Pattern[str], int]] = [
    (_any(r"day after tomorrow", r"parso?n?", r"naalai marunaal", "परसों", "நாளை மறுநாள்"), 2),
    (_any(r"tomorrow", r"tmrw?", r"kal", r"naalai", "कल", "நாளை"), 1),
    (_any(r"today", r"aaj", r"indru", "आज", "இன்று"), 0),
]
_SLOTS: list[tuple[re.Pattern[str], Slot]] = [
    (_any(r"morning", r"subah", r"savere", r"kaalai", "सुबह", "காலை"), Slot.MORNING),
    (_any(r"afternoon", r"noon", r"dopa?e?hr?a?r?", r"mathiyam", "दोपहर", "மதியம்"), Slot.AFTERNOON),
    (_any(r"evening", r"shaa?m", r"maalai", "शाम", "மாலை"), Slot.EVENING),
]  # fmt: skip

_YES = {
    "yes", "yeah", "yep", "yup", "ok", "okay", "correct", "sure", "confirm", "confirmed", "haan",
    "han", "haa", "ha", "ji", "sahi", "theek", "thik", "हाँ", "हां", "हा", "जी", "सही", "ठीक",
    "ஆம்", "ஆமா", "ஆமாம்", "சரி",
}  # fmt: skip
_NO = {"no", "nope", "nah", "wrong", "incorrect", "nahi", "nahin", "na", "galat", "नहीं", "ना",
       "गलत", "இல்லை", "தவறு"}  # fmt: skip
_FILLER = {
    "is", "it", "its", "it's", "that", "that's", "this", "right", "hai", "bilkul", "please",
    "sir", "madam", "bhaiya", "all", "good", "fine", "the", "oh", "s", "my", "actually",
    "है", "தான்", "बिल्कुल", "sorry", "maaf",
    "कीजिए", "माफ़", "माफ", "மன்னிக்கவும்", "pincode", "pin", "पिनकोड", "பின்கோடு",
}  # fmt: skip

_PINCODE = re.compile(r"(?<!\d)\d{5,6}(?!\d)")  # 5 digits are kept so the caller can reject them
_PIN_WORD = _any(r"pin ?code", r"pin", "पिनकोड", "पिन", "பின்கோடு")
_LANDMARK_BEFORE = re.compile(
    r"^(?:near|landmark|opp(?:osite)?\.?|behind|next to)\s*:?\s+(.+)$", re.IGNORECASE
)
_LANDMARK_AFTER = re.compile(r"^(.+?)\s+(?:ke paas|ke pass|के पास|அருகில்|அருகே)$", re.IGNORECASE)
_INTRO = re.compile(
    r"^(?:it is|it's|its|my address is|the address is|address is|"
    r"(?:(?:my|mera|naya|sahi|poora|new|correct|full) )*(?:address|pata)(?: hai| is)?|"
    r"(?:मेरा |नया |सही )?पता(?: है)?|முகவரி)\s*:?\s*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RuleReading:
    intent: Intent
    day_offset: int | None = None
    slot: Slot | None = None
    address_line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    # A pure yes/no or a bare pincode: answered without asking the LLM.
    confident: bool = False


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_SPLIT.split(text.lower()) if t]


def find_day(text: str) -> int | None:
    for pattern, offset in _DAYS:
        if pattern.search(text):
            return offset
    return None


def find_slot(text: str) -> Slot | None:
    for pattern, slot in _SLOTS:
        if pattern.search(text):
            return slot
    return None


def _yes_or_no(tokens: list[str]) -> Intent | None:
    words = set(tokens)
    if not words or not words <= _YES | _NO | _FILLER:
        return None
    yes, no = bool(words & _YES), bool(words & _NO)
    if yes and not no:
        return Intent.CONFIRM_YES
    if no and not yes:
        return Intent.CONFIRM_NO
    return None


@dataclass(frozen=True)
class Address:
    line1: str | None
    landmark: str | None
    pincode: str | None


def read_address(text: str) -> Address:
    """Address line, landmark and pincode from one message, wherever they are found."""
    pincodes = _PINCODE.findall(PHONE.sub(" ", text))
    pincode = pincodes[-1] if pincodes else None
    sentences = [s for s in _SENTENCE_SPLIT.split(text.strip()) if s]
    line1 = landmark = None
    for sentence in reversed(sentences):
        parts = [p.strip(" .।") for p in sentence.split(",")]
        parts = [p for p in parts if p]
        if len(parts) < 2:
            continue
        if ":" in parts[0]:
            parts[0] = parts[0].rsplit(":", 1)[1].strip()
        parts[0] = _INTRO.sub("", parts[0]).strip()
        kept = []
        for part in parts:
            marked = _LANDMARK_BEFORE.match(part) or _LANDMARK_AFTER.match(part)
            if marked:
                landmark = marked.group(1).strip()
            elif _PINCODE.search(part) and (_PIN_WORD.search(part) or part == parts[-1]):
                continue
            elif not all(token in _FILLER for token in _tokens(part)):
                kept.append(part)  # "Sorry" or "it is" alone is not part of an address
        if kept and (landmark or pincode):
            line1 = ", ".join(kept)
            break
    return Address(line1, landmark, pincode)


def read(text: str) -> RuleReading:
    text = ascii_digits(text)
    tokens = _tokens(text)
    address = read_address(text)
    day, slot = find_day(text), find_slot(text)
    found = RuleReading(
        Intent.UNCLEAR,
        address_line1=address.line1,
        landmark=address.landmark,
        pincode=address.pincode,
    )

    if _RTO.search(text):
        return replace(found, intent=Intent.RTO)
    if _DISCOUNT.search(text):
        return replace(found, intent=Intent.DISCOUNT)
    if _PREPAID.search(text):
        return replace(found, intent=Intent.PREPAID)
    if address.line1 or address.landmark:
        return replace(found, intent=Intent.ADDRESS_UPDATE)
    if address.pincode:
        # "Sorry, 400021 hai": a bare correction needs no LLM.
        rest = [t for t in tokens if t != address.pincode]
        confident = all(t in _FILLER for t in rest)
        return replace(found, intent=Intent.ADDRESS_UPDATE, confident=confident)
    if slot is None and _OFF_TOPIC.search(text):
        return RuleReading(Intent.OFF_TOPIC)
    if day is not None or slot is not None or _WANTS_IT.search(text):
        return RuleReading(Intent.REATTEMPT, day_offset=day, slot=slot)
    answer = _yes_or_no(tokens)
    if answer is not None:
        return RuleReading(answer, confident=True)
    if _OFF_TOPIC.search(text):
        return RuleReading(Intent.OFF_TOPIC)
    return RuleReading(Intent.UNCLEAR)
