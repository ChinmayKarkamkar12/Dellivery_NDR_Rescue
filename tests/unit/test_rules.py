"""Rules-only reading. Phrasings are written for these tests, not taken from the pilot data."""

import pytest

from app.agent.intents import Intent
from app.agent.rules import read, read_address
from app.tms.commands import Slot

M, A, E = Slot.MORNING, Slot.AFTERNOON, Slot.EVENING


@pytest.mark.parametrize(
    ("text", "day", "slot"),
    [
        ("Tomorrow morning is fine", 1, M),
        ("I'm free tomorrow evening, send it then", 1, E),
        ("come day after tomorrow, afternoon please", 2, A),
        ("Can you deliver today in the evening?", 0, E),
        ("kal subah 10 baje bhej dena", 1, M),
        ("parson shaam ko aana bhaiya", 2, E),
        ("aaj dopahar mein aa jao", 0, A),
        ("कल दोपहर को दे जाना", 1, A),
        ("परसों सुबह भेज दीजिए", 2, M),
        ("நாளைக்கு மதியம் கொண்டு வாங்க", 1, A),
        ("நாளை மறுநாள் காலை வாருங்கள்", 2, M),
        ("இன்று மாலை அனுப்புங்கள்", 0, E),
        ("haan chahiye", None, None),
        ("Please deliver on Friday", None, None),  # weekdays are left to the LLM
    ],
)
def test_reattempt_day_and_slot(text: str, day: int | None, slot: Slot | None) -> None:
    reading = read(text)
    assert (reading.intent, reading.day_offset, reading.slot) == (Intent.REATTEMPT, day, slot)
    assert not reading.confident


@pytest.mark.parametrize(
    ("text", "line1", "landmark", "pincode"),
    [
        (
            "My address is House 7, MG Road, Indiranagar, opposite Metro station, pincode 560038",
            "House 7, MG Road, Indiranagar",
            "Metro station",
            "560038",
        ),
        (
            "Wrong address. New address: 12B Lake View Towers, Civil Lines, petrol pump ke paas, "
            "pin 226001",
            "12B Lake View Towers, Civil Lines",
            "petrol pump",
            "226001",
        ),
        (
            "पता बदलना है। Flat 4, Ram Niwas, Gandhi Chowk, पोस्ट ऑफिस के पास, पिनकोड 302001",
            "Flat 4, Ram Niwas, Gandhi Chowk",
            "पोस्ट ऑफिस",
            "302001",
        ),
        (
            "புதிய முகவரி. Door 5, Gandhi Street, bus stand அருகில், பின்கோடு 600017",
            "Door 5, Gandhi Street",
            "bus stand",
            "600017",
        ),
        (
            "It is Shop 3, Station Road, near the water tank, 41101",
            "Shop 3, Station Road",
            "the water tank",
            "41101",  # 5 digits: kept as given so the agent can reject it and ask again
        ),
    ],
)
def test_address(text: str, line1: str, landmark: str, pincode: str) -> None:
    reading = read(text)
    assert reading.intent is Intent.ADDRESS_UPDATE
    assert (reading.address_line1, reading.landmark, reading.pincode) == (line1, landmark, pincode)
    assert not reading.confident


@pytest.mark.parametrize(
    "text",
    ["560038", "Sorry, the pincode is 560038", "Oh sorry, it's 560038", "माफ़ कीजिए, 560038 है"],
)
def test_bare_pincode_correction_needs_no_llm(text: str) -> None:
    reading = read(text)
    assert (reading.intent, reading.pincode, reading.confident) == (
        Intent.ADDRESS_UPDATE,
        "560038",
        True,
    )
    assert reading.address_line1 is None


def test_pincode_with_other_words_is_not_confident() -> None:
    reading = read("pincode is 560038 but deliver tomorrow")
    assert reading.pincode == "560038"
    assert not reading.confident


@pytest.mark.parametrize("text", ["call me on 9876543210", "call me on 98765 43210"])
def test_a_phone_number_is_not_a_pincode(text: str) -> None:
    assert read_address(text).pincode is None


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("Yes that's right", Intent.CONFIRM_YES),
        ("ok", Intent.CONFIRM_YES),
        ("ji haan bilkul", Intent.CONFIRM_YES),
        ("बिल्कुल सही", Intent.CONFIRM_YES),
        ("சரி தான்", Intent.CONFIRM_YES),
        ("No, that's wrong", Intent.CONFIRM_NO),
        ("nahi galat hai", Intent.CONFIRM_NO),
        ("இல்லை", Intent.CONFIRM_NO),
    ],
)
def test_yes_and_no_need_no_llm(text: str, intent: Intent) -> None:
    reading = read(text)
    assert (reading.intent, reading.confident) == (intent, True)


@pytest.mark.parametrize("text", ["yes no", "hmm", "who is this?"])
def test_unclear(text: str) -> None:
    reading = read(text)
    assert reading.intent is Intent.UNCLEAR
    assert not reading.confident


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("I didn't order anything, please cancel", Intent.RTO),
        ("Not interested, I don't want it", Intent.RTO),
        ("mujhe nahi chahiye, wapas le jao", Intent.RTO),
        ("मुझे नहीं चाहिए", Intent.RTO),
        ("எனக்கு வேண்டாம்", Intent.RTO),
        ("can I pay through GPay?", Intent.PREPAID),
        ("UPI se kar dunga", Intent.PREPAID),
        ("ऑनलाइन पेमेंट करूँगा", Intent.PREPAID),
        ("give me 10% off and I'll take it", Intent.DISCOUNT),
        ("kuch chhoot milegi?", Intent.DISCOUNT),
        ("I want a refund first", Intent.DISCOUNT),
        ("who won the match yesterday", Intent.OFF_TOPIC),
        ("ek accha phone batao", Intent.OFF_TOPIC),
    ],
)
def test_other_intents(text: str, intent: Intent) -> None:
    assert read(text).intent is intent


def test_not_home_is_not_a_refusal() -> None:
    reading = read("main ghar pe nahi tha, kal shaam ko bhejo")
    assert (reading.intent, reading.day_offset, reading.slot) == (Intent.REATTEMPT, 1, E)


def test_a_day_with_an_off_topic_word_is_off_topic() -> None:
    assert read("what was the score today").intent is Intent.OFF_TOPIC


@pytest.mark.parametrize(
    "text",
    [
        "Address hai Flat 3, Lake View, Ring Road, near Post Office, pincode 560038",
        "mera naya address hai Flat 3, Lake View, Ring Road, near Post Office, 560038",
        "नया पता है Flat 3, Lake View, Ring Road, Post Office के पास, 560038",
        "முகவரி Flat 3, Lake View, Ring Road, Post Office அருகில், 560038",
    ],
)
def test_address_intros_are_not_part_of_the_address(text: str) -> None:
    address = read_address(text)
    assert address.line1 == "Flat 3, Lake View, Ring Road"
    assert (address.landmark, address.pincode) == ("Post Office", "560038")


@pytest.mark.parametrize(
    ("text", "slot"),
    [
        ("tomorrow before noon", M),
        ("tomorrow before lunch", M),
        ("tomorrow, any time in the first half", M),
        ("tomorrow in the second half", A),
        ("tomorrow around noon", A),
    ],
)
def test_halves_of_the_day(text: str, slot: Slot) -> None:
    assert read(text).slot == slot


@pytest.mark.parametrize(
    "text", ["cancel the order", "I ordered by mistake, take it back", "please take this back"]
)
def test_ways_of_asking_for_a_return(text: str) -> None:
    assert read(text).intent is Intent.RTO


@pytest.mark.parametrize(
    ("text", "day"),
    [
        # The day that comes with a time is the delivery day.
        ("salary kal aayegi, parso shaam ko le aana", 2),
        ("I get paid tomorrow, come day after tomorrow morning", 2),
        # Both offered with a time: still the customer's choice to make.
        ("kal ya parso shaam", None),
        ("tomorrow evening, or day after tomorrow morning", None),
    ],
)
def test_the_day_that_comes_with_a_time(text: str, day: int | None) -> None:
    assert read(text).day_offset == day


@pytest.mark.parametrize(
    "text",
    [
        "I changed my mind, not interested anymore",
        "please send the parcel back to the company",
        "mujhe ye order nahi lena",
        "rehne do, return kar do",
        "मुझे यह सामान नहीं लेना है",
        "எனக்கு இந்த ஆர்டர் தேவையில்லை",
    ],
)
def test_more_ways_of_asking_for_a_return(text: str) -> None:
    assert read(text).intent is Intent.RTO


@pytest.mark.parametrize("text", ["நான் ஜிபே பண்றேன்", "கூகுள் பே செய்கிறேன்", "गूगल पे कर दूंगा"])
def test_payment_apps_in_their_own_script(text: str) -> None:
    assert read(text).intent is Intent.PREPAID


@pytest.mark.parametrize(
    ("text", "line1", "landmark", "pincode"),
    [
        # "opp." is not the end of a sentence
        (
            "It's Plot 9, Sector 4, Vashi, opp. Inorbit mall, 400703",
            "Plot 9, Sector 4, Vashi",
            "Inorbit mall",
            "400703",
        ),
        ("14, Rose Villa, Aundh Road", "14, Rose Villa, Aundh Road", None, None),
        ("landmark is Medipoint hospital", None, "Medipoint hospital", None),
    ],
)
def test_addresses_people_actually_type(
    text: str, line1: str | None, landmark: str | None, pincode: str | None
) -> None:
    found = read(text)
    assert (found.address_line1, found.landmark, found.pincode) == (line1, landmark, pincode)
