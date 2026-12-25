"""What a call says, as TwiML. The chat messages are read out as they are; only the keypad
menu and the closing lines are written here, in all four languages."""

from collections.abc import Sequence
from xml.sax.saxutils import escape, quoteattr

from app.db.enums import Language

EN, HI, HG, TA = Language.EN, Language.HI, Language.HINGLISH, Language.TA

# (language, voice). Aditi reads both Indian English and Hindi, so it suits Hinglish too.
VOICES = {
    EN: ("en-IN", "Polly.Aditi"),
    HI: ("hi-IN", "Polly.Aditi"),
    HG: ("en-IN", "Polly.Aditi"),
    TA: ("ta-IN", "Google.ta-IN-Standard-C"),
}
_PRESS = {
    EN: "For {label}, press {digit}.",
    HI: "{label} के लिए {digit} दबाएँ।",
    HG: "{label} ke liye {digit} dabaiye.",
    TA: "{label} என்றால் {digit} ஐ அழுத்தவும்.",
}
# A dash between two hours in a chip label, said as a word.
_TO = {EN: " to ", HI: " से ", HG: " se ", TA: " முதல் "}
BYE = {
    EN: "Thank you. You can also reply in the chat. Goodbye.",
    HI: "धन्यवाद। आप चैट में भी जवाब दे सकते हैं।",
    HG: "Dhanyavaad. Aap chat mein bhi jawab de sakte hain.",
    TA: "நன்றி. நீங்கள் சாட்டிலும் பதிலளிக்கலாம்.",
}
WORKING = {
    EN: "We are still recording your choice. We will confirm it in the chat. Goodbye.",
    HI: "आपका जवाब अभी दर्ज हो रहा है। हम चैट में पुष्टि करेंगे।",
    HG: "Aapka jawab abhi record ho raha hai. Hum chat mein confirm karenge.",
    TA: "உங்கள் பதில் பதிவாகிறது. சாட்டில் உறுதி செய்வோம்.",
}


def say(text: str, language: Language) -> str:
    code, voice = VOICES[language]
    return f"<Say language={quoteattr(code)} voice={quoteattr(voice)}>{escape(text)}</Say>"


def options(labels: Sequence[str], language: Language) -> str:
    return " ".join(
        _PRESS[language].format(label=label.replace("–", _TO[language]), digit=digit)  # noqa: RUF001
        for digit, label in enumerate(labels, start=1)
    )


def response(*verbs: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{"".join(verbs)}</Response>'


def ask(texts: Sequence[str], labels: Sequence[str], language: Language, action: str) -> str:
    """Read the messages, offer the choices, and wait for one key."""
    spoken = "".join(say(text, language) for text in texts)
    gather = (
        f'<Gather numDigits="1" timeout="8" method="POST" action={quoteattr(action)}>'
        f"{spoken}{say(options(labels, language), language)}</Gather>"
    )
    return response(gather, say(BYE[language], language))


def tell(texts: Sequence[str], closing: str, language: Language) -> str:
    """Read the messages and hang up: there is nothing a key could answer."""
    return response(*(say(text, language) for text in texts), say(closing, language), "<Hangup/>")
