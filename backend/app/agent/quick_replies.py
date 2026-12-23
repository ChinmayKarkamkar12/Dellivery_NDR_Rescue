"""Tap-to-send answers for the chat page, in the customer's language.

Each chip has a short `label` to show and the `text` it sends. The text goes through the normal
turn like anything typed, so it must be something the rules read without an LLM: the tests
check every chip in every language against `rules.read`.
"""

from dataclasses import dataclass
from datetime import date

from app.agent.brand import DEFAULT_RULES, BrandRules
from app.agent.policy import Asked, Draft, bookable_days
from app.db.enums import Action, ConversationState, Language, ReasonCode
from app.tms.commands import Slot

EN, HI, HG, TA = Language.EN, Language.HI, Language.HINGLISH, Language.TA


@dataclass(frozen=True)
class QuickReply:
    label: str
    text: str


# Words the rules read, and short labels for the chip.
_DAY_WORDS = {
    EN: ("today", "tomorrow", "day after tomorrow"),
    HI: ("आज", "कल", "परसों"),
    HG: ("aaj", "kal", "parso"),
    TA: ("இன்று", "நாளை", "நாளை மறுநாள்"),
}
_DAY_LABELS = {
    EN: ("Today", "Tomorrow", "Day after"),
    HI: ("आज", "कल", "परसों"),
    HG: ("Aaj", "Kal", "Parso"),
    TA: ("இன்று", "நாளை", "நாளை மறுநாள்"),
}
_WEEKDAYS = {
    EN: ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    HI: ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"),
    HG: ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    TA: ("திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"),
}
_SLOT_WORDS = {
    EN: {Slot.MORNING: "morning", Slot.AFTERNOON: "afternoon", Slot.EVENING: "evening"},
    HI: {Slot.MORNING: "सुबह", Slot.AFTERNOON: "दोपहर", Slot.EVENING: "शाम"},
    HG: {Slot.MORNING: "subah", Slot.AFTERNOON: "dopahar", Slot.EVENING: "shaam"},
    TA: {Slot.MORNING: "காலை", Slot.AFTERNOON: "மதியம்", Slot.EVENING: "மாலை"},
}
_HOURS = {Slot.MORNING: "9–1", Slot.AFTERNOON: "1–5", Slot.EVENING: "5–9"}  # noqa: RUF001 - an en dash
_YES = {EN: ("Yes", "yes"), HI: ("हाँ", "हाँ"), HG: ("Haan", "haan"), TA: ("ஆமா", "ஆமா")}
_NO = {EN: ("No", "no"), HI: ("नहीं", "नहीं"), HG: ("Nahi", "nahi"), TA: ("இல்லை", "இல்லை")}
_PAY_ONLINE = {
    EN: ("Pay online", "I'll pay online"),
    HI: ("ऑनलाइन पेमेंट", "मैं ऑनलाइन पेमेंट करूँगा"),
    HG: ("Online pay", "main online pay karunga"),
    TA: ("ஆன்லைனில் கட்டுகிறேன்", "online la pay panren"),
}
_RETURN = {
    EN: ("Return it", "I don't want it, return it"),
    HI: ("वापस भेजें", "मुझे नहीं चाहिए, वापस भेज दो"),
    HG: ("Wapas bhejo", "mujhe nahi chahiye, wapas bhej do"),
    TA: ("திருப்பி அனுப்புங்கள்", "எனக்கு வேண்டாம், திருப்பி அனுப்புங்கள்"),
}
# Chips that go away when a brand switches the choice off.
_ACTION_CHIPS = ((Action.PREPAID, _PAY_ONLINE), (Action.RTO, _RETURN))
# The bot waits for an answer only in these.
_ASKING = {
    ConversationState.OPENED,
    ConversationState.COLLECTING,
    ConversationState.CONFIRMING,
    ConversationState.NO_RESPONSE,
}


def _day(day: date, today: date, language: Language) -> tuple[str, str]:
    """(label, text) for a day."""
    offset = (day - today).days
    if 0 <= offset <= 2:
        return _DAY_LABELS[language][offset], _DAY_WORDS[language][offset]
    name = _WEEKDAYS[language][day.weekday()]
    return name, name


def _day_slot(day: date, slot: Slot, today: date, language: Language) -> QuickReply:
    label, text = _day(day, today, language)
    return QuickReply(f"{label} {_HOURS[slot]}", f"{text} {_SLOT_WORDS[language][slot]}")


def _pair(words: dict[Language, tuple[str, str]], language: Language) -> QuickReply:
    label, text = words[language]
    return QuickReply(label, text)


def quick_replies(
    state: ConversationState,
    reason: ReasonCode,
    draft: Draft,
    language: Language,
    today: date,
    rules: BrandRules = DEFAULT_RULES,
) -> list[QuickReply]:
    if state not in _ASKING:
        return []
    chips = _chips(reason, draft, language, today, rules.max_days)
    off = {words[language][1] for action, words in _ACTION_CHIPS if action not in rules.allowed}
    return [chip for chip in chips if chip.text not in off]


def _chips(
    reason: ReasonCode, draft: Draft, language: Language, today: date, max_days: int
) -> list[QuickReply]:
    days = bookable_days(today, max_days)
    # Tomorrow first when it can be booked: today's slots may already have passed.
    soon = [day for day in days if day > today][:2] or days[:1]
    morning_evening = [
        _day_slot(day, slot, today, language)
        for day in soon
        for slot in (Slot.MORNING, Slot.EVENING)
    ]
    match draft.asked:
        case Asked.CONFIRM:
            return [_pair(_YES, language), _pair(_NO, language)]
        case Asked.SLOT if draft.day is not None:
            return [_day_slot(draft.day, slot, today, language) for slot in Slot]
        case Asked.DAY:
            return [QuickReply(*_day(day, today, language)) for day in days[:3]]
        case Asked.DAY_AND_SLOT:
            return morning_evening
        case Asked.WANTS_IT if reason is ReasonCode.CUSTOMER_REFUSED:
            return [
                *morning_evening[:1], _pair(_PAY_ONLINE, language), _pair(_RETURN, language)
            ]  # fmt: skip
        case Asked.WANTS_IT:
            return [*morning_evening[:2], _pair(_RETURN, language)]
        case Asked.NOTHING if reason is ReasonCode.COD_NOT_READY:
            return [_pair(_PAY_ONLINE, language), *morning_evening[1:2]]
    return []
