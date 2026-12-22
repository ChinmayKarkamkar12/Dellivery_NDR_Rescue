"""Which language a message is in, so the reply follows the customer."""

import pytest

from app.agent.language import detect
from app.db.enums import Language

EN, HI, HG, TA = Language.EN, Language.HI, Language.HINGLISH, Language.TA


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Please deliver it tomorrow evening", EN),
        ("I want to pay online", EN),
        ("kal shaam ko bhej do", HG),
        ("Bhai kal evening chalega, around 7", HG),  # code-mixed: Hinglish
        ("paytm se pay kar dunga", HG),
        ("wapas le jao bhai", HG),
        ("paani la do bhai", HG),
        ("मुझे कल सुबह चाहिए", HI),
        ("पता: Flat 4, MG Road, पिनकोड 560038", HI),  # any Devanagari: Hindi
        ("நாளை மாலை அனுப்புங்கள்", TA),
        ("Door 3, Nehru Street, bus stand அருகில்", TA),
        ("online la pay panren", TA),  # romanised Tamil gets Tamil-script replies
        ("naalaikku saayangalam vaanga", TA),
        ("sari", TA),
        ("yes", None),  # too short to tell: keep the conversation's language
        ("ok", None),
        ("560038", None),
        ("Flat 7", None),
    ],
)
def test_detect(text: str, language: Language | None) -> None:
    assert detect(text) is language
