"""When the customer wants the parcel: a day and a slot, read without the LLM, in four languages.

- Days: today / tomorrow / day after, "in 2 days", weekdays ("next Monday", "shukravar",
  "வெள்ளிக்கிழமை"), dates ("24th", "25 Dec", "26/12", "24 tarikh", "24ஆம் தேதி"), "next week".
- Times: slot words, and clock times ("6 pm", "10 baje", "மாலை 6 மணிக்கு", "after 5") mapped to
  morning 9-13, afternoon 13-17, evening 17-21. Anything else is out of hours.
- A day that is negated ("not today", "aaj nahi", "இன்று வேண்டாம்") or in a past-tense clause
  ("kal ghar pe nahi tha": kal is yesterday there) doesn't count.
- Two different days, or two different slots, give None: the LLM or a question decides.

Offsets are returned as they are, even in the past or beyond the booking window: the policy
decides what is bookable and says why not.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from app.tms.commands import Slot

_SPLIT = re.compile(r"[,.;!?।|]+|\s(?:but|lekin|magar|लेकिन|मगर|ஆனால்)\s", re.IGNORECASE)
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5,
    "ஒரு": 1, "ஒன்று": 1, "இரண்டு": 2, "ரெண்டு": 2, "மூன்று": 3, "நான்கு": 4,
    "oru": 1, "rendu": 2, "irandu": 2, "moonu": 3,
}  # fmt: skip
_NUM = rf"(\d{{1,2}}|{'|'.join(sorted(_NUMBER_WORDS, key=len, reverse=True))})"
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
    "oct": 10, "nov": 11, "dec": 12, "जनवरी": 1, "फरवरी": 2, "मार्च": 3, "अप्रैल": 4, "मई": 5,
    "जून": 6, "जुलाई": 7, "अगस्त": 8, "सितंबर": 9, "अक्टूबर": 10, "नवंबर": 11, "दिसंबर": 12,
}  # fmt: skip
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?|" + "|".join(
    m for m in _MONTHS if not m.isascii()
)
_WEEKDAYS: list[tuple[int, list[str]]] = [
    (0, ["monday", "somvar", "somwar", "सोमवार", "திங்கள்", "thingal", "thinkal"]),
    (1, ["tuesday", "tues", "mangalvar", "mangalwar", "मंगलवार", "செவ்வாய்", "sevvai"]),
    (2, ["wednesday", "weds", "budhvar", "budhwar", "बुधवार", "புதன்", "budhan", "puthan"]),
    (3, ["thursday", "thurs", "guruvar", "guruwar", "veervar", "brihaspativar", "गुरुवार",
         "बृहस्पतिवार", "वीरवार", "வியாழன்", "vyazhan", "viyazhan"]),
    (4, ["friday", "fri", "shukravar", "shukrawar", "shukrwar", "shukarvar", "शुक्रवार",
         "வெள்ளி", "velli"]),
    (5, ["saturday", "shanivar", "shaniwar", "शनिवार", "சனி", "sani"]),
    (6, ["sunday", "ravivar", "raviwar", "itvar", "itwar", "रविवार", "इतवार", "ஞாயிறு",
         "nyayiru", "gnayiru"]),
]  # fmt: skip

_PART_OF_DAY: list[tuple[str, list[str]]] = [
    ("morning", ["before noon", "before lunch", "first half", "lunch se pehle",
                 "dopahar se pehle", "दोपहर से पहले",
                 "morning", "subah", "subha", "savere", "sawere", "kaalai", "kalai",
                 "सुबह", "सवेरे", "காலை"]),
    ("afternoon", ["second half", "afternoon", "after lunch", "lunch time", "lunch ke baad",
                   "lunch",
                   "noon", "dopahar", "dopehar", "dupahar", "dophar", "mathiyam", "madhiyam",
                   "दोपहर", "மதியம்"]),
    ("evening", ["evening", "shaam", "sham", "saam", "maalai", "malai", "saayangalam",
                 "sayangalam", "शाम", "மாலை", "சாயங்காலம்"]),
    ("night", ["night", "raat", "raath", "रात", "இரவு", "iravu", "ராத்திரி", "raathiri"]),
]  # fmt: skip
_SLOT_OF = {"morning": Slot.MORNING, "afternoon": Slot.AFTERNOON, "evening": Slot.EVENING}

# English puts the negation before the word ("not today"); Hindi, Hinglish and Tamil after it
# ("aaj nahi", "இன்று வேண்டாம்"). So in "aaj nahi kal", only aaj is turned down.
_NEGATION_BEFORE = re.compile(
    r"(?<!\w)(?:not|can'?t|cannot|won'?t|don'?t)(?:\s+(?:in|on|at|the|this|come|deliver))*\s*$",
    re.IGNORECASE,
)
_NEGATION_AFTER = re.compile(
    r"\s*(?:ko\s+|को\s+|is\s+|will\s+)?(?:(?<!\w)(?:nahi|nahin|nai|mat|vendam|venam|illa|"
    r"illai|mudiyathu|not|won'?t)(?!\w)|नहीं|मत|வேண்டாம்|இல்லை|முடியாது)",
    re.IGNORECASE,
)
_PAST = re.compile(
    r"(?<!\w)(?:was|wasn'?t|were|weren'?t|tha|thi|yesterday)(?!\w)|था|थी|थे|இருந்தேன்",
    re.IGNORECASE,
)
_AFTER = re.compile(r"(?:after|ke ?baad|ke ?bad|के बाद|மேல்|பிறகு|அப்புறம்)", re.IGNORECASE)
_BEFORE = re.compile(r"(?:before|by|until|till|se pehle|tak|से पहले|तक|முன்)", re.IGNORECASE)


# "kal ya parso": the customer offers two days, so neither is chosen for them.
_EITHER = re.compile(r"(?<!\w)(?:or|ya|illana)(?!\w)|या|அல்லது|இல்லைன்னா", re.IGNORECASE)


def _words(*words: str) -> str:
    """Latin words on word boundaries; Indic words anywhere (case endings attach to them)."""
    latin = [w for w in words if w.isascii()]
    indic = [w for w in words if not w.isascii()]
    parts = []
    if latin:
        parts.append(rf"(?<![\w'])(?:{'|'.join(sorted(latin, key=len, reverse=True))})(?!\w)")
    parts += sorted(indic, key=len, reverse=True)
    return "|".join(parts)


_RELATIVE: list[tuple[re.Pattern[str], int]] = [
    (re.compile(_words("day after tomorrow", "day after tmrw", "day after tmr", "day after",
                       "parso",
                       "parson", "parsoon", "परसों", "நாளை மறுநாள்", "naalai marunaal",
                       "nalai marunal", "marunaal", "மறுநாள்"), re.IGNORECASE), 2),
    (re.compile(_words("tomorrow", "tmrw", "tmr", "tmw", "tomorow", "tommorow", "tommorrow",
                       "kal", "कल", "நாளை", "naalai", "naalaikku", "nalaiku", "nalaikku",
                       "naalaiku", "nalai"), re.IGNORECASE), 1),
    (re.compile(_words("today", "tday", "aaj", "आज", "இன்று", "இன்னைக்கு", "indru", "inniku",
                       "innaiku"), re.IGNORECASE), 0),
    (re.compile(_words("next week", "agle hafte", "agle week", "अगले हफ्ते", "अगले सप्ताह",
                       "அடுத்த வாரம்", "adutha vaaram"), re.IGNORECASE), 7),
]  # fmt: skip
_IN_DAYS = re.compile(
    rf"(?:in|after)\s+{_NUM}\s+days?|{_NUM}\s+(?:din|दिन)\s*(?:baad|bad|mein|बाद|में)|"
    rf"{_NUM}\s*(?:நாள்|நாட்கள்|naal)\s*(?:கழித்து|கழிச்சு|kazhithu|kalichu)",
    re.IGNORECASE,
)
_WEEKDAY = [(day, re.compile(_words(*names), re.IGNORECASE)) for day, names in _WEEKDAYS]
_DATE_PATTERNS = [
    # 25 Dec, 25th of December, 25 दिसंबर
    re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({_MONTH})", re.IGNORECASE),
    # Dec 25, December 25th
    re.compile(rf"({_MONTH})\s*(\d{{1,2}})(?:st|nd|rd|th)?(?!\d)", re.IGNORECASE),
    # 25/12, 25-12-2026
    re.compile(r"(?<![\d/])(\d{1,2})[/-](\d{1,2})(?:[/-]\d{2,4})?(?![\d/])"),
    # 24th, 24 tarikh, 24ஆம் தேதி
    re.compile(
        r"(?<!\d)(\d{1,2})(?:st|nd|rd|th|\s*(?:tarikh|tareekh|tarik|तारीख|तारिख)|"
        r"\s*-?\s*(?:ஆம்|ம்)?\s*தேதி)(?!\w)",
        re.IGNORECASE,
    ),
]
_PART_PATTERNS = [(name, re.compile(_words(*words), re.IGNORECASE)) for name, words in _PART_OF_DAY]
_HOUR_PATTERNS = [
    # 6 pm, 7:30 am, 6pm
    re.compile(r"(?<![\d:/])(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)(?!\w)", re.IGNORECASE),
    # 10 baje, 4 बजे, 6 மணிக்கு, 6 o'clock
    re.compile(
        r"(?<![\d:/])(\d{1,2})(?:[:.](\d{2}))?\s*(?:baje|bje|बजे|மணி|manikku|mani|o'?clock)",
        re.IGNORECASE,
    ),
    # 18:00
    re.compile(r"(?<![\d:/])(\d{1,2}):(\d{2})(?!\d)"),
    # around 11, after 5, by 7
    re.compile(
        r"(?<!\w)(?:around|about|at|by|after|before|till|until|from)\s+(\d{1,2})(?:[:.](\d{2}))?"
        # A number with its own unit belongs to the patterns above: "at 10 pm", "by 7:30 am".
        r"(?!\s*(?:\d|[:.]\d|st|nd|rd|th|%|days?|din|tarikh|/|a\.?m|p\.?m|baje|bje|बजे|மணி|"
        r"mani|o'?clock))",
        re.IGNORECASE,
    ),
]


@dataclass(frozen=True)
class When:
    day_offset: int | None = None
    slot: Slot | None = None
    out_of_hours: bool = False  # a time was given, but it's outside 9 am to 9 pm
    mentions_day: bool = False  # some day was named, even if it didn't count or was ambiguous
    mentions_time: bool = False
    # Clauses that only turn a day down ("not today"), so the caller can ignore them when
    # looking for other intents: "இன்று வேண்டாம்" is not a return request.
    refused: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Mention:
    start: int
    end: int
    day: int | None = None  # an offset
    part: str | None = None  # morning / afternoon / evening / night
    hour: tuple[int, int, str | None, str] | None = None  # hour, minute, am/pm, text before


def _number(token: str) -> int:
    return int(token) if token.isdigit() else _NUMBER_WORDS[token.lower()]


def _date_offset(day: int, month: int | None, today: date) -> int | None:
    try:
        if month is None:
            found = date(today.year, today.month, day)
            if found < today:
                year, month = divmod(today.month, 12)  # the same day next month
                found = date(today.year + year, month + 1, day)
        else:
            found = date(today.year, month, day)
            if (today - found).days > 180:  # "5 Jan" said in December is next year
                found = date(today.year + 1, month, day)
    except ValueError:
        return None
    return (found - today).days


def _month(token: str) -> int:
    return _MONTHS[token[:3].lower()] if token.isascii() else _MONTHS[token]


def _mentions(clause: str, today: date | None) -> list[_Mention]:
    found: list[_Mention] = []
    for pattern, offset in _RELATIVE:
        found += [_Mention(m.start(), m.end(), day=offset) for m in pattern.finditer(clause)]
    for m in _IN_DAYS.finditer(clause):
        number = next(g for g in m.groups() if g)
        found.append(_Mention(m.start(), m.end(), day=_number(number)))
    if today is not None:
        for weekday, pattern in _WEEKDAY:
            ahead = (weekday - today.weekday()) % 7 or 7  # "Tuesday" said on a Tuesday: next one
            found += [_Mention(m.start(), m.end(), day=ahead) for m in pattern.finditer(clause)]
        for index, pattern in enumerate(_DATE_PATTERNS):
            for m in pattern.finditer(clause):
                groups = m.groups()
                if index == 0:
                    dated: int | None = _date_offset(int(groups[0]), _month(groups[1]), today)
                elif index == 1:
                    dated = _date_offset(int(groups[-1]), _month(groups[0]), today)
                elif index == 2:
                    month = int(groups[1])
                    dated = _date_offset(int(groups[0]), month, today) if month <= 12 else None
                else:
                    dated = _date_offset(int(groups[0]), None, today)
                if dated is not None:
                    found.append(_Mention(m.start(), m.end(), day=dated))
    for name, pattern in _PART_PATTERNS:
        found += [_Mention(m.start(), m.end(), part=name) for m in pattern.finditer(clause)]
    for pattern in _HOUR_PATTERNS:
        for m in pattern.finditer(clause):
            hour = int(m.group(1))
            minute = int(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else 0
            meridiem = m.group(3).lower().replace(".", "") if m.lastindex == 3 else None
            if hour <= 23 and minute <= 59:
                around = clause[max(0, m.start() - 12) : m.end() + 14]
                found.append(_Mention(m.start(), m.end(), hour=(hour, minute, meridiem, around)))
    # Longest first, then drop anything overlapping it: "day after tomorrow" over "tomorrow".
    found.sort(key=lambda x: (-(x.end - x.start), x.start))
    kept: list[_Mention] = []
    for mention in found:
        if all(mention.end <= k.start or mention.start >= k.end for k in kept):
            kept.append(mention)
    return sorted(kept, key=lambda x: x.start)


def _negated(clause: str, mention: _Mention) -> bool:
    before = clause[max(0, mention.start - 24) : mention.start]
    return bool(_NEGATION_BEFORE.search(before) or _NEGATION_AFTER.match(clause, mention.end))


def _hour_24(hour: int, minute: int, meridiem: str | None, parts: set[str]) -> float:
    if meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    elif meridiem is None and hour < 12:
        if parts & {"afternoon", "evening", "night"}:
            hour += 12
        elif "morning" not in parts and hour <= 8:
            hour += 12  # "6 baje" with nothing else: 6 pm, not 6 am
        if "night" in parts and hour < 15:  # "raat 1 baje" is past midnight
            hour -= 12
    return hour + minute / 60


def _slot_for(hour: float) -> Slot | None:
    if 9 <= hour < 13:
        return Slot.MORNING
    if 13 <= hour < 17:
        return Slot.AFTERNOON
    if 17 <= hour < 21:
        return Slot.EVENING
    return None


def read_when(text: str, today: date | None = None) -> When:
    """`today` (IST) is needed for weekdays and dates; without it only relative days count."""
    days: set[int] = set()
    timed_days: set[int] = set()  # days named in the same clause as a time
    word_slots: set[Slot] = set()
    clock_slots: set[Slot | None] = set()  # None: a clock time outside the windows
    night = mentions_day = mentions_time = False
    refused: list[str] = []
    for clause in (c for c in _SPLIT.split(text) if c and c.strip()):
        mentions = _mentions(clause, today)
        past = bool(_PAST.search(clause))
        parts = {m.part for m in mentions if m.part and not _negated(clause, m)}
        for mention in mentions:
            negated = _negated(clause, mention)
            if mention.day is not None:
                mentions_day = True
                if negated and len(mentions) == 1:
                    refused.append(clause)
                if not (negated or past):
                    days.add(mention.day)
                    if parts or any(m.hour for m in mentions):
                        timed_days.add(mention.day)
            elif mention.part is not None:
                mentions_time = True
                if negated:
                    continue
                if mention.part in _SLOT_OF:
                    word_slots.add(_SLOT_OF[mention.part])
                else:
                    night = True  # "night" on its own
            elif mention.hour is not None:
                mentions_time = True
                hour, minute, meridiem, around = mention.hour
                at = _hour_24(hour, minute, meridiem, parts)
                if _BEFORE.search(around) and not _AFTER.search(around):
                    at -= 1  # "by 11", "11 baje tak": some time before
                clock_slots.add(_slot_for(at))
    # A clock time is more precise than a part-of-day word: "subah 8 baje" is out of hours.
    if clock_slots:
        slots = {s for s in clock_slots if s is not None}
        out_of_hours = not slots
    else:
        slots = word_slots
        out_of_hours = night and not slots
    slot = next(iter(slots)) if len(slots) == 1 else None
    # "Salary comes tomorrow, bring it the day after in the evening": the day with the time.
    if len(days) > 1 and len(timed_days) == 1 and not _EITHER.search(text):
        days = timed_days
    return When(
        day_offset=next(iter(days)) if len(days) == 1 else None,
        slot=slot,
        out_of_hours=out_of_hours,
        mentions_day=mentions_day,
        mentions_time=mentions_time,
        refused=tuple(refused),
    )


def resolve(today: date, offset: int) -> date:
    return today + timedelta(days=offset)
