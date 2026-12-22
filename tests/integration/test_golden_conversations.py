"""Golden conversations through the eval hooks: one per reason per language, plus switches,
code-mixed and romanised messages. Rules only (no LLM), fake TMS, real Postgres and Redis.

Every reply must be one of our templates in the language of the customer's last message that
showed one (or the previous one, for "yes" or a bare pincode), and the TMS must end up with
exactly the expected write. Phrasings are written for these tests, not taken from client data.
"""

import re
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.agent.templates import TEMPLATES
from app.db.enums import Language
from tests.integration.test_eval_hooks import Hooks, hooks  # noqa: F401 - the fixture

EN, HI, HG, TA = Language.EN, Language.HI, Language.HINGLISH, Language.TA


def _pattern(template: str) -> re.Pattern[str]:
    parts = re.split(r"\{\w+\}", template)
    return re.compile(".+?".join(re.escape(part) for part in parts), re.DOTALL)


_BY_LANGUAGE = {
    language: [_pattern(texts[language]) for texts in TEMPLATES.values()] for language in Language
}


def language_of(reply: str) -> set[Language]:
    return {
        lang for lang, patterns in _BY_LANGUAGE.items() if any(p.fullmatch(reply) for p in patterns)
    }


@dataclass(frozen=True)
class Golden:
    name: str
    reason: str
    preferred: str | None  # the NDR's preferred_language
    turns: list[tuple[str, Language]]  # what the customer says, the language we must answer in
    write: str | None  # the TMS write expected at the end, or None
    check: dict[str, Any] = field(default_factory=dict)  # fields of the shipment afterwards


GOLDEN: list[Golden] = [
    # English
    Golden("en not reachable", "CUSTOMER_NOT_REACHABLE", "en",
           [("Yes I still want it", EN), ("Thursday after 6 pm", EN), ("yes", EN)],
           "reattempt", {"next_attempt": {"date": "2026-12-24", "slot": "evening"}}),
    Golden("en address, 5-digit pincode first", "ADDRESS_ISSUE", "en",
           [("Flat 12B, Lake View Towers, Baner Road, near Balewadi stadium, pincode 41104", EN),
            ("411045", EN), ("yes", EN)],
           "address", {"pincode": "411045"}),
    Golden("en future, corrected at the read-back", "FUTURE_DELIVERY_REQUESTED", "en",
           [("can you come on friday at 11", EN), ("No, make it 3 pm", EN), ("yes", EN)],
           "reattempt", {"next_attempt": {"date": "2026-12-25", "slot": "afternoon"}}),
    Golden("en refused", "CUSTOMER_REFUSED", None,
           [("I never ordered this, take it back", EN), ("yes", EN)], "rto"),
    Golden("en cod", "COD_NOT_READY", "en",
           [("I'll pay by UPI", EN), ("ok", EN)], "payment-mode"),
    # Hindi
    Golden("hi not reachable", "CUSTOMER_NOT_REACHABLE", "hi",
           [("हाँ चाहिए, कल शाम 6 बजे भेज दीजिए", HI), ("हाँ", HI)],
           "reattempt", {"next_attempt": {"date": "2026-12-23", "slot": "evening"}}),
    Golden("hi address", "ADDRESS_ISSUE", "hi",
           [("नया पता: मकान 21, शिव कॉलोनी, गली 4, हनुमान मंदिर के पास, पिनकोड 411014", HI),
            ("हाँ सही है", HI)],
           "address", {"pincode": "411014"}),
    Golden("hi future", "FUTURE_DELIVERY_REQUESTED", "hi",
           [("गुरुवार सुबह", HI), ("जी हाँ", HI)],
           "reattempt", {"next_attempt": {"date": "2026-12-24", "slot": "morning"}}),
    Golden("hi refused", "CUSTOMER_REFUSED", "hi",
           [("मुझे नहीं चाहिए, वापस कर दो", HI), ("हाँ", HI)], "rto"),
    Golden("hi cod", "COD_NOT_READY", "hi",
           [("मैं ऑनलाइन भुगतान करूँगा", HI), ("हाँ", HI)], "payment-mode"),
    # Hinglish (the TMS never says hinglish: the customer's first reply decides)
    Golden("hinglish not reachable, time out of hours", "CUSTOMER_NOT_REACHABLE", None,
           [("haan bhai chahiye, kal raat 10 baje aa jao", HG), ("achha toh shaam ko", HG),
            ("haan", HG)],
           "reattempt", {"next_attempt": {"date": "2026-12-23", "slot": "evening"}}),
    Golden("hinglish address without a house number", "ADDRESS_ISSUE", "hi",
           [("Address hai Shanti Niwas, MG Road, SBI ke paas, pincode 411001", HG),
            ("Flat 7", HG), ("haan sahi hai", HG)],
           "address", {"pincode": "411001"}),
    Golden("hinglish future", "FUTURE_DELIVERY_REQUESTED", None,
           [("parso dopahar 2 baje", HG), ("haan ji", HG)],
           "reattempt", {"next_attempt": {"date": "2026-12-24", "slot": "afternoon"}}),
    Golden("hinglish refused", "CUSTOMER_REFUSED", None,
           [("order cancel kar do, nahi chahiye", HG), ("haan", HG)], "rto"),
    Golden("hinglish cod", "COD_NOT_READY", None,
           [("paytm se pay kar dunga", HG), ("theek hai", HG)], "payment-mode"),
    # Tamil
    Golden("ta not reachable", "CUSTOMER_NOT_REACHABLE", "ta",
           [("ஆம் வேண்டும், நாளை காலை 10 மணிக்கு", TA), ("ஆம்", TA)],
           "reattempt", {"next_attempt": {"date": "2026-12-23", "slot": "morning"}}),
    Golden("ta address", "ADDRESS_ISSUE", "ta",
           [("புதிய முகவரி: வீடு 5, காந்தி தெரு, பேருந்து நிலையம் அருகில், பின்கோடு 411002", TA),
            ("சரி", TA)],
           "address", {"pincode": "411002"}),
    Golden("ta future", "FUTURE_DELIVERY_REQUESTED", "ta",
           [("வெள்ளிக்கிழமை மாலை", TA), ("ஆம்", TA)],
           "reattempt", {"next_attempt": {"date": "2026-12-25", "slot": "evening"}}),
    Golden("ta refused", "CUSTOMER_REFUSED", "ta",
           [("எனக்கு வேண்டாம், திருப்பி அனுப்புங்கள்", TA), ("ஆம்", TA)], "rto"),
    Golden("ta cod, romanised", "COD_NOT_READY", None,
           [("naan online pay panren, link anuppunga", TA), ("sari", TA)], "payment-mode"),
    # Switching and mixing
    Golden("english then hindi", "CUSTOMER_NOT_REACHABLE", None,
           [("yes please deliver", EN), ("कल सुबह", HI), ("हाँ", HI)],
           "reattempt", {"next_attempt": {"date": "2026-12-23", "slot": "morning"}}),
    Golden("code-mixed", "FUTURE_DELIVERY_REQUESTED", None,
           [("Tomorrow evening chalega, 7 baje", HG), ("haan", HG)],
           "reattempt", {"next_attempt": {"date": "2026-12-23", "slot": "evening"}}),
    Golden("tamil then english", "CUSTOMER_NOT_REACHABLE", "ta",
           [("நாளை மாலை", TA), ("Actually make it Thursday morning", EN), ("yes", EN)],
           "reattempt", {"next_attempt": {"date": "2026-12-24", "slot": "morning"}}),
    Golden("landmark asked again", "ADDRESS_ISSUE", "en",
           [("House 9, Rose Villa, Baner Road, 411045", EN), ("there is no landmark", EN),
            ("SBI ATM", EN), ("yes", EN)],
           "address", {"pincode": "411045"}),
    Golden("three noes go to a human", "COD_NOT_READY", "en",
           [("pay online", EN), ("no", EN), ("pay online", EN), ("no", EN), ("pay online", EN),
            ("no", EN)],
           None),
]  # fmt: skip


@pytest.mark.parametrize("golden", GOLDEN, ids=[g.name for g in GOLDEN])
async def test_golden_conversation(hooks: Hooks, golden: Golden) -> None:  # noqa: F811
    awb = hooks.ndr(golden.reason, language=golden.preferred)
    conversation_id, opener = await hooks.start(awb)
    opening = Language(golden.preferred) if golden.preferred else EN
    assert opening in language_of(opener[0]), opener

    for text, language in golden.turns:
        replies = await hooks.say(conversation_id, text)
        assert replies, f"no reply to {text!r}"
        for reply in replies:
            assert language in language_of(reply), f"{text!r} -> {reply!r}"

    writes = [kind for written, kind in hooks.tms.writes if written == awb]
    assert writes == ([golden.write] if golden.write else [])
    shipment = hooks.tms.shipments[awb]
    for key, value in golden.check.items():
        got = shipment["address"]["pincode"] if key == "pincode" else shipment[key]
        assert got == value, key


def test_every_reason_has_a_golden_conversation_in_every_language() -> None:
    covered = {(g.reason, g.turns[0][1]) for g in GOLDEN}
    reasons = {g.reason for g in GOLDEN}
    assert {(r, lang) for r in reasons for lang in Language} <= covered
    assert len(reasons) == 5
