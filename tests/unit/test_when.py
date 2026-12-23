"""Days and times in four languages. Phrasings written for these tests; the held-out set in
tests/golden is kept apart for measuring accuracy."""

from datetime import date

import pytest

from app.agent.templates import TEMPLATES
from app.agent.when import read_when
from app.db.enums import Language
from app.tms.commands import Slot

TUESDAY = date(2026, 12, 22)  # +1 Wed 23, +2 Thu 24, +3 Fri 25, +4 Sat 26, +5 Sun, +6 Mon 28
M, A, E, X = Slot.MORNING, Slot.AFTERNOON, Slot.EVENING, "out"

CASES: list[tuple[str, int | None, Slot | str | None]] = [
    # English: relative days and slot words
    ("tomorrow morning", 1, M),
    ("Tmrw evening works", 1, E),
    ("today afternoon if possible", 0, A),
    ("day after tomorrow please", 2, None),
    ("day after tmrw, morning", 2, M),
    ("in 3 days", 3, None),
    ("after two days in the evening", 2, E),
    ("next week sometime", 7, None),
    # English: weekdays and dates
    ("Friday", 3, None),
    ("this Thursday morning", 2, M),
    ("next Wednesday evening", 1, E),
    ("on Tuesday", 7, None),  # said on a Tuesday: the next one
    ("Sunday afternoon", 5, A),
    ("Monday at 10 am", 6, M),
    ("on the 24th", 2, None),
    ("26th morning", 4, M),
    ("Dec 25 at 2pm", 3, A),
    ("25th of December, evening", 3, E),
    ("26/12 around 6", 4, E),
    ("24-12-2026 at noon", 2, A),
    ("on the 20th", 29, None),  # the 20th has passed: next month's
    ("5 Jan", 14, None),
    ("2nd", 11, None),
    # English: clock times
    ("tomorrow at 9", 1, M),
    ("tomorrow 12:30 pm", 1, M),
    ("tomorrow 1 pm", 1, A),
    ("tomorrow 4:45pm", 1, A),
    ("tomorrow at 5 pm", 1, E),
    ("tomorrow around 8:30 pm", 1, E),
    ("tomorrow 9 pm", 1, X),
    ("tomorrow 11 pm", 1, X),
    ("tomorrow 6 am", 1, X),
    ("tomorrow at 18:30", 1, E),
    ("tomorrow by 12", 1, M),
    ("tomorrow before 5", 1, A),
    ("tomorrow after 2", 1, A),
    ("tomorrow at night", 1, X),
    ("tomorrow night at 8", 1, E),
    ("tomorrow at 10 pm", 1, X),
    ("tomorrow at 10:30 am", 1, M),
    ("come by 8:30 am", None, X),
    # English: turned down, past, ambiguous
    ("not today, Thursday evening", 2, E),
    ("today is not possible, tomorrow", 1, None),
    ("I wasn't home today. Tomorrow evening", 1, E),
    ("tomorrow or day after", None, None),
    ("morning or evening, either is fine", None, None),
    ("not in the morning, evening is better", None, E),
    # Hinglish
    ("kal subah", 1, M),
    ("kal shaam 7 baje", 1, E),
    ("parso dopahar", 2, A),
    ("aaj sham ko", 0, E),
    ("parson subah 10 baje", 2, M),
    ("kal 3 baje", 1, A),
    ("kal 8 baje", 1, E),
    ("kal subah 8 baje", 1, X),
    ("kal raat 9 baje", 1, X),
    ("kal 12 baje tak", 1, M),
    ("kal 5 baje ke baad", 1, E),
    ("3 din baad", 3, None),
    ("do din baad subah", 2, M),
    ("shukravar ko", 3, None),
    ("somwar subah", 6, M),
    ("agle hafte", 7, None),
    ("25 tarikh ko shaam", 3, E),
    ("aaj nahi kal", 1, None),
    ("kal nahi parso", 2, None),
    ("kal ghar pe nahi tha, aaj shaam aa jao", 0, E),
    ("kal main bahar tha", None, None),
    ("subah nahi, shaam ko", None, E),
    # Hindi
    ("कल सुबह", 1, M),
    ("परसों शाम", 2, E),
    ("आज दोपहर में", 0, A),
    ("कल शाम 7 बजे", 1, E),
    ("कल 3 बजे", 1, A),
    ("कल सुबह 7 बजे", 1, X),
    ("कल 11 बजे तक", 1, M),
    ("शुक्रवार सुबह", 3, M),
    ("सोमवार को", 6, None),
    ("तीन दिन बाद", 3, None),
    ("25 तारीख को", 3, None),
    ("25 दिसंबर शाम", 3, E),
    ("आज नहीं, परसों", 2, None),
    ("कल मैं घर पर नहीं था", None, None),
    ("अगले हफ्ते", 7, None),
    ("रात को", None, X),
    # Tamil script
    ("நாளை காலை", 1, M),
    ("நாளைக்கு மாலை", 1, E),
    ("இன்று மதியம்", 0, A),
    ("நாளை மறுநாள் மாலை", 2, E),
    ("நாளை மாலை 7 மணிக்கு", 1, E),
    ("நாளை 3 மணிக்கு", 1, A),
    ("நாளை காலை 10 மணி", 1, M),
    ("நாளை இரவு", 1, X),
    ("வெள்ளிக்கிழமை காலை", 3, M),
    ("திங்கள் மாலை", 6, E),
    ("மூன்று நாள் கழித்து", 3, None),
    ("25ஆம் தேதி", 3, None),
    ("இன்று வேண்டாம், நாளை", 1, None),
    ("அடுத்த வாரம்", 7, None),
    # Romanised Tamil
    ("naalai kaalai", 1, M),
    ("naalaikku maalai", 1, E),
    ("nalaiku mathiyam", 1, A),
    ("indru saayangalam", 0, E),
    ("naalai marunaal kaalai", 2, M),
    ("velli kizhamai maalai", 3, E),
    ("naalai 4 manikku", 1, A),
    # Nothing to read
    ("yes", None, None),
    ("Flat 302, pincode 560038", None, None),
    ("Flat 7", None, None),  # "at 7" inside "Flat" is not a time
    ("I will pay 499", None, None),
]


@pytest.mark.parametrize(("text", "day", "slot"), CASES)
def test_day_and_slot(text: str, day: int | None, slot: Slot | str | None) -> None:
    when = read_when(text, TUESDAY)
    got_slot: Slot | str | None = "out" if when.out_of_hours else when.slot
    assert (when.day_offset, got_slot) == (day, slot)


def test_there_are_at_least_80_phrases_across_the_languages() -> None:
    assert len(CASES) >= 80


def test_without_today_weekdays_and_dates_are_left_alone() -> None:
    assert read_when("Friday evening").day_offset is None
    assert read_when("Friday evening").mentions_day is False
    assert read_when("kal shaam").day_offset == 1


def test_a_turned_down_day_is_reported_so_it_is_not_read_as_a_refusal() -> None:
    assert read_when("இன்று வேண்டாம், நாளை காலை", TUESDAY).refused == ("இன்று வேண்டாம்",)
    assert read_when("tomorrow morning", TUESDAY).refused == ()


def test_naming_a_day_counts_even_when_it_is_ambiguous() -> None:
    when = read_when("tomorrow or day after", TUESDAY)
    assert when.mentions_day and when.day_offset is None


def test_no_english_reply_puts_on_before_a_day() -> None:
    """A day label can start with "today" or "tomorrow": "on tomorrow" isn't English."""
    broken = [t.name for t, texts in TEMPLATES.items() if "on {day" in texts[Language.EN]]

    assert broken == []
