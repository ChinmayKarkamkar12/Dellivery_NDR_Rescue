"""Deterministic reading of a customer message, in English, Hindi, Hinglish and Tamil.

Two jobs:
- the parts that must never depend on the LLM: yes/no, pincodes and the address itself (the
  LLM never sees an address, so only these rules can capture one);
- the whole reading when no LLM answers in time, at lower quality.
"""

import re
from dataclasses import dataclass, replace
from datetime import date

from app.agent.intents import Intent
from app.agent.when import read_when
from app.safety.pii import PHONE, ascii_digits
from app.tms.commands import Slot

# Split on spaces and punctuation, not \w: Python's \w drops Devanagari and Tamil vowel signs.
_TOKEN_SPLIT = re.compile(r"[\s,.!?;:()\"'।|]+")
_SENTENCE_SPLIT = re.compile(
    r"(?<=[.!?।])(?<!opp\.)(?<!Opp\.)(?<!no\.)(?<!No\.)(?<!H\.)(?<!h\.)\s+"
)


def _any(*patterns: str) -> re.Pattern[str]:
    """Latin words match on word boundaries; Indic phrases match anywhere."""
    parts = [rf"(?<!\w)(?:{p})(?!\w)" if p.isascii() else p for p in patterns]
    return re.compile("|".join(parts), re.IGNORECASE)


_RTO = _any(
    r"never ordered", r"did ?n[o']?t order", r"not ordered", r"cancel", r"return (it|this)",
    r"send (it|this) back", r"(don'?t|do not|no longer) want", r"refuse",
    r"take (it|this|the (parcel|order)) back", r"ordered (it )?by mistake",
    r"not interested", r"send (the|my) (parcel|order|package) back", r"nahi?n? lena",
    r"return kar\w*", "नहीं लेना", "தேவையில்லை",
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
    r"payment link", r"pay kar", r"card se", r"google ?pay", r"net ?banking",
    r"(credit|debit) card", r"pay (it )?(by|with|through|via) card", r"bhim",
    "जीपे", "गूगल पे", "फोनपे", "फ़ोन पे", "पेटीएम", "ஜிபே", "கூகுள் பே", "போன்பே", "பேடிஎம்",
    "ऑनलाइन", "पेमेंट", "यूपीआई", "भुगतान", "ஆன்லைன்", "செலுத்த",
)  # fmt: skip
_OFF_TOPIC = _any(
    r"match", r"cricket", r"score", r"recommend", r"weather", r"movie", r"phone batao",
    r"kaun jeeta", "मैच", "कौन जीता", "மேட்ச்", "ஜெயித்த",
)  # fmt: skip
_WANTS_IT = _any(
    r"want it", r"deliver", r"send it", r"come", r"chahiye", r"bhej", r"aa ja", r"le aao",
    "चाहिए", "भेज", "आ जा", "வேண்டும்", "அனுப்பு", "வாருங்கள்",
)  # fmt: skip

_YES = {
    "yes", "yeah", "yep", "yup", "ok", "okay", "correct", "sure", "confirm", "confirmed", "haan",
    "han", "haa", "ha", "ji", "sahi", "theek", "thik", "हाँ", "हां", "हा", "जी", "सही", "ठीक",
    "ஆம்", "ஆமா", "ஆமாம்", "சரி", "sari", "seri", "aama", "aamam", "aam",
}  # fmt: skip
_NO = {"no", "nope", "nah", "wrong", "incorrect", "nahi", "nahin", "na", "galat", "नहीं", "ना",
       "गलत", "இல்லை", "தவறு", "illa", "illai", "thappu", "none", "nothing"}  # fmt: skip
_FILLER = {
    "is", "it", "its", "it's", "that", "that's", "this", "right", "hai", "bilkul", "please",
    "sir", "madam", "bhaiya", "all", "good", "fine", "the", "oh", "s", "my", "actually",
    "thats", "very", "absolutely", "exactly",
    "है", "தான்", "बिल्कुल", "sorry", "maaf",
    "कीजिए", "माफ़", "माफ", "மன்னிக்கவும்", "pincode", "pin", "पिनकोड", "பின்கோடு",
    # "There is no landmark nearby", "koi landmark nahi hai": a no, not a landmark called that.
    "there", "landmark", "nearby", "near", "here", "koi", "कोई", "लैंडमार्क", "पास", "लेंडमार्क",
    "லேண்ட்மார்க்", "ஏதும்", "ஏதுவும்", "எதுவும்", "any",
}  # fmt: skip

# Words that may follow a "yes" when it repeats what was just read back: "yes cancel it".
_REPEATS = {
    "cancel", "return", "send", "back", "pay", "online", "i", "ill", "ll", "will", "order",
    "parcel", "them", "go", "ahead", "do", "it", "kar", "karo", "karunga", "karungi", "de",
    "दो", "कर", "करो", "रद्द", "वापस",
}  # fmt: skip
# How an address given without pincode or landmark still shows itself: it starts at a door.
_HOUSE_START = re.compile(
    r"^(?:(?:flat|house|h\.? ?no\.?|plot|door|फ्लैट|मकान|வீடு|எண்)\s*(?:no\.?\s*)?[\w/-]*\d|"
    r"[a-z]-\d+)",
    re.IGNORECASE,
)
_BARE_HOUSE = re.compile(r"\d{1,4}[a-zA-Z]?(?:/\d{1,4})?")
_PINCODE = re.compile(r"(?<!\d)\d{5,6}(?!\d)")  # 5 digits are kept so the caller can reject them
_PIN_WORD = _any(r"pin ?code", r"pin", "पिनकोड", "पिन", "பின்கோடு")
_LANDMARK_BEFORE = re.compile(
    r"^(?:near|landmark(?: is| hai)?|opp(?:osite)?\.?|behind|next to)\s*:?\s+(.+)$", re.IGNORECASE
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
    out_of_hours: bool = False  # a time outside 9 am to 9 pm, and no slot
    # A pure yes/no or a bare pincode: answered without asking the LLM.
    confident: bool = False


def _starts_at_a_door(parts: list[str]) -> bool:
    """ "Flat 3, ..." or "14, Rose Villa, Aundh Road": an address even without a pincode."""
    if _HOUSE_START.match(parts[0]):
        return True
    return len(parts) >= 3 and bool(_BARE_HOUSE.fullmatch(parts[0]))


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_SPLIT.split(text.lower()) if t]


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


def affirms(text: str) -> bool:
    """A yes that only repeats the request. Any other word ("don't", "wait", a day) fails it."""
    tokens = _tokens(text)
    return bool(tokens) and tokens[0] in _YES and set(tokens) <= _YES | _FILLER | _REPEATS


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
        if kept and (landmark or pincode or _starts_at_a_door(kept)):
            line1 = ", ".join(kept)
            break
    if line1 is None and landmark is None:
        # "near the police station", sent on its own.
        lone = text.strip().strip(".।!")
        marked = _LANDMARK_BEFORE.match(lone) or _LANDMARK_AFTER.match(lone)
        if marked and "," not in lone:
            when = read_when(lone)
            if not (when.mentions_day or when.mentions_time):
                landmark = marked.group(1).strip()
    return Address(line1, landmark, pincode)


def read(text: str, today: date | None = None) -> RuleReading:
    """`today` (IST) lets weekdays and dates count; without it only relative days do."""
    text = ascii_digits(text)
    tokens = _tokens(text)
    address = read_address(text)
    when = read_when(text, today)
    day, slot = when.day_offset, when.slot
    # "இன்று வேண்டாம், நாளை காலை": turning a day down is not turning the parcel down.
    wants = text
    for clause in when.refused:
        wants = wants.replace(clause, " ")
    found = RuleReading(
        Intent.UNCLEAR,
        address_line1=address.line1,
        landmark=address.landmark,
        pincode=address.pincode,
    )

    if _RTO.search(wants):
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
    if when.mentions_day or when.mentions_time or _WANTS_IT.search(text):
        return RuleReading(
            Intent.REATTEMPT, day_offset=day, slot=slot, out_of_hours=when.out_of_hours
        )
    answer = _yes_or_no(tokens)
    if answer is not None:
        return RuleReading(answer, confident=True)
    if _OFF_TOPIC.search(text):
        return RuleReading(Intent.OFF_TOPIC)
    return RuleReading(Intent.UNCLEAR)
