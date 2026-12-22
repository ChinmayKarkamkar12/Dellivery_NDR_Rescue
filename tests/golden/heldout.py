# ruff: noqa: E501
"""Held-out customer messages for measuring extraction accuracy per language.

Written before the date and time rules were extended, and never used by unit tests or to tune
rules: `scripts/check_extraction.py` reads them to report accuracy, rules only and with the LLM.
Made-up text only; no client data.

Offsets are counted from TODAY, a Tuesday. Slot "X" means a time outside 9 am to 9 pm.
"""

from dataclasses import dataclass, field
from datetime import date

TODAY = date(2026, 12, 22)  # Tuesday: +1 Wed, +2 Thu, +3 Fri 25, +4 Sat, +5 Sun, +6 Mon


@dataclass(frozen=True)
class Case:
    language: str
    text: str
    intent: str
    day: int | None = None
    slot: str | None = None  # "morning" | "afternoon" | "evening" | "X" | None
    address: dict[str, str] = field(default_factory=dict)  # line1, landmark, pincode
    topic: str = "slot"  # where errors cluster: slot, address, intent, confirm


def _r(lang: str, text: str, day: int | None, slot: str | None) -> Case:
    return Case(lang, text, "reattempt", day, slot)


def _a(lang: str, text: str, line1: str | None, landmark: str | None, pincode: str | None) -> Case:
    found = {"line1": line1, "landmark": landmark, "pincode": pincode}
    return Case(
        lang,
        text,
        "address_update",
        address={k: v for k, v in found.items() if v is not None},
        topic="address",
    )


def _i(lang: str, text: str, intent: str) -> Case:
    topic = "confirm" if intent.startswith("confirm") else "intent"
    return Case(lang, text, intent, topic=topic)


M, A, E, X = "morning", "afternoon", "evening", "X"

CASES: list[Case] = [
    # English
    _r("en", "Can you come tomorrow around 11?", 1, M),
    _r("en", "deliver on friday evening pls", 3, E),
    _r("en", "Thursday after lunch works for me", 2, A),
    _r("en", "I'll be home on the 24th, any time after 6 pm", 2, E),
    _r("en", "not today, tomorrow morning", 1, M),
    _r("en", "send it day after tmrw in the evening", 2, E),
    _r("en", "Please try again at 3pm tomorrow", 1, A),
    _r("en", "can u deliver at 10 at night tomorrow", 1, X),
    _r("en", "Saturday morning would be best", 4, M),
    _r("en", "next Monday, evening", 6, E),
    _r("en", "in 2 days, around noon", 2, A),
    _r("en", "come by 7:30 am tomorrow", 1, X),
    _r("en", "25th Dec afternoon", 3, A),
    _r("en", "I want it, but only after 5", None, E),
    _r("en", "Wednesday", 1, None),
    _r("en", "evening please", None, E),
    _a("en", "Correct address: 45, 2nd Cross, Jayanagar 4th Block, landmark Cafe Coffee Day, 560011",
       "45, 2nd Cross, Jayanagar 4th Block", "Cafe Coffee Day", "560011"),
    _a("en", "The pincode is 41100", None, None, "41100"),
    _a("en", "House no 9, Rose Villa, Baner Road, behind Big Bazaar, pin 411045",
       "House no 9, Rose Villa, Baner Road", "Big Bazaar", "411045"),
    _i("en", "Yes that's right", "confirm_yes"),
    _i("en", "no thats wrong", "confirm_no"),
    _i("en", "Can I pay through Google Pay instead?", "prepaid"),
    _i("en", "I don't need this anymore, send it back", "rto"),
    _i("en", "will you give me 20% off if I take it", "discount"),
    _i("en", "who won the cricket match yesterday", "off_topic"),
    # Hinglish
    _r("hinglish", "kal 11 baje tak aa jana", 1, M),
    _r("hinglish", "shukrawar ko shaam mein bhejo", 3, E),
    _r("hinglish", "guruvar dopahar theek rahega", 2, A),
    _r("hinglish", "kal ghar pe nahi tha, parso shaam ko bhej do", 2, E),
    _r("hinglish", "aaj nahi, kal subah", 1, M),
    _r("hinglish", "24 tarikh ko 4 baje", 2, A),
    _r("hinglish", "raat ko 10 baje aa sakte ho kya kal", 1, X),
    _r("hinglish", "shaniwar subah bhej dena bhaiya", 4, M),
    _r("hinglish", "2 din baad shaam ko", 2, E),
    _r("hinglish", "kal lunch ke baad", 1, A),
    _r("hinglish", "somvar ko aana", 6, None),
    _r("hinglish", "parso", 2, None),
    _r("hinglish", "6 baje ke baad kabhi bhi kal", 1, E),
    _a("hinglish", "Naya address: Makan 14, Gali 3, Laxmi Nagar, mandir ke paas, 110092",
       "Makan 14, Gali 3, Laxmi Nagar", "mandir", "110092"),
    _a("hinglish", "pincode galat tha, sahi wala 226016 hai", None, None, "226016"),
    _a("hinglish", "B-12, Kanti Nagar, Boring Road, Patna, SBI ke paas, pin 80000",
       "B-12, Kanti Nagar, Boring Road, Patna", "SBI", "80000"),
    _i("hinglish", "haan ji bilkul sahi", "confirm_yes"),
    _i("hinglish", "nahi galat hai", "confirm_no"),
    _i("hinglish", "paytm se pay kar dunga", "prepaid"),
    _i("hinglish", "mujhe nahi chahiye ye order, wapas le jao", "rto"),
    _i("hinglish", "kuch discount milega kya", "discount"),
    _i("hinglish", "aaj match kaun jeeta", "off_topic"),
    # Hindi
    _r("hi", "कल 11 बजे तक आ जाइए", 1, M),
    _r("hi", "शुक्रवार शाम को भेजिए", 3, E),
    _r("hi", "गुरुवार दोपहर ठीक रहेगा", 2, A),
    _r("hi", "कल मैं घर पर नहीं था, परसों शाम को भेज दीजिए", 2, E),
    _r("hi", "आज नहीं, कल सुबह", 1, M),
    _r("hi", "24 तारीख को 4 बजे", 2, A),
    _r("hi", "कल रात 10 बजे आ सकते हैं क्या", 1, X),
    _r("hi", "शनिवार सुबह भेज देना", 4, M),
    _r("hi", "दो दिन बाद शाम को", 2, E),
    _r("hi", "सोमवार को आइए", 6, None),
    _r("hi", "परसों", 2, None),
    _r("hi", "शाम 6 बजे के बाद", None, E),
    _a("hi", "नया पता: मकान 14, गली 3, लक्ष्मी नगर, मंदिर के पास, 110092",
       "मकान 14, गली 3, लक्ष्मी नगर", "मंदिर", "110092"),
    _a("hi", "पिनकोड 302012 है", None, None, "302012"),
    _a("hi", "फ्लैट 8, सूर्या अपार्टमेंट, हज़रतगंज, बैंक के पास, पिन 22600",
       "फ्लैट 8, सूर्या अपार्टमेंट, हज़रतगंज", "बैंक", "22600"),
    _i("hi", "हाँ जी सही है", "confirm_yes"),
    _i("hi", "नहीं, गलत है", "confirm_no"),
    _i("hi", "मैं यूपीआई से पेमेंट करूँगा", "prepaid"),
    _i("hi", "मुझे यह ऑर्डर नहीं चाहिए, वापस कर दीजिए", "rto"),
    _i("hi", "कुछ छूट मिलेगी क्या", "discount"),
    _i("hi", "आज मौसम कैसा है", "off_topic"),
    # Tamil (script and romanised)
    _r("ta", "நாளை 11 மணிக்கு வாருங்கள்", 1, M),
    _r("ta", "வெள்ளிக்கிழமை மாலை அனுப்புங்கள்", 3, E),
    _r("ta", "வியாழன் மதியம் சரி", 2, A),
    _r("ta", "இன்று வேண்டாம், நாளை காலை", 1, M),
    _r("ta", "24ஆம் தேதி மாலை 6 மணிக்கு", 2, E),
    _r("ta", "நாளை இரவு 10 மணிக்கு வர முடியுமா", 1, X),
    _r("ta", "சனிக்கிழமை காலை கொண்டு வாங்க", 4, M),
    _r("ta", "இரண்டு நாள் கழித்து மாலை", 2, E),
    _r("ta", "திங்கள்கிழமை வாங்க", 6, None),
    _r("ta", "நாளை மறுநாள்", 2, None),
    _r("ta", "naalaikku saayangalam anuppunga", 1, E),
    _r("ta", "nalaiku kaalai vaanga", 1, M),
    _r("ta", "naalai mathiyam 2 manikku", 1, A),
    _a("ta", "புதிய முகவரி: வீடு 21, காந்தி தெரு, அண்ணா நகர், பள்ளி அருகில், 600040",
       "வீடு 21, காந்தி தெரு, அண்ணா நகர்", "பள்ளி", "600040"),
    _a("ta", "பின்கோடு 641002", None, None, "641002"),
    _a("ta", "Door 3, Nehru Street, RS Puram, temple அருகே, pin 64100",
       "Door 3, Nehru Street, RS Puram", "temple", "64100"),
    _i("ta", "ஆமாம் சரி", "confirm_yes"),
    _i("ta", "இல்லை தவறு", "confirm_no"),
    _i("ta", "நான் ஆன்லைனில் பணம் செலுத்துகிறேன்", "prepaid"),
    _i("ta", "எனக்கு இந்த ஆர்டர் வேண்டாம், திருப்பி அனுப்புங்கள்", "rto"),
    _i("ta", "ஏதாவது தள்ளுபடி கிடைக்குமா", "discount"),
    _i("ta", "நேற்று மேட்ச் யார் ஜெயித்தார்கள்", "off_topic"),
]  # fmt: skip
