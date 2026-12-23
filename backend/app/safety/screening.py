"""Checks every inbound message before the LLM: opt-out first, then abuse.

Client rules (from the pilot data):
- "stop" inside an insult ("stop wasting my time") is abuse, not an opt-out, so a bare "stop"
  only counts when it is (nearly) the whole message;
- explicit opt-out wording ("stop messaging me") always wins, even with an insult in it: we
  must never message someone who asked us to stop;
- soft wording ("don't disturb me") is an opt-out on its own, but with an insult it is abuse:
  the client's gold data closes those politely, without an opt-out write. Either way nothing
  more is sent by the bot.
"""

import re
from enum import StrEnum

_SPLIT = re.compile(r"[\s,.!?;:()\"'।|*~-]+")


class Screen(StrEnum):
    OPT_OUT = "opt_out"
    ABUSE = "abuse"
    CLEAR = "clear"


def _any(*patterns: str) -> re.Pattern[str]:
    parts = [rf"(?<!\w)(?:{p})(?!\w)" if p.isascii() else p for p in patterns]
    return re.compile("|".join(parts), re.IGNORECASE)


# Whole message, after dropping politeness words.
_BARE_OPT_OUT = {
    "stop", "stopp", "stop all", "stop it", "stop this", "unsubscribe", "unsub", "opt out",
    "optout", "band", "band karo", "bas karo", "ruko", "रोको", "बंद", "बंद करो", "बस करो",
    "நிறுத்து", "நிறுத்துங்கள்", "நிறுத்தவும்",
}  # fmt: skip
_POLITE = {"please", "pls", "plz", "now", "ji", "bhai", "bhaiya", "sir", "kar", "do", "दो", "जी"}

_OPT_OUT = _any(
    r"unsubscribe", r"opt[ -]?out",
    r"(?:stop|quit) (?:messaging|sending|texting|contacting|calling|the messages|"
    r"these messages|(?:all )?(?:msgs?|messages|sms))",
    r"(?:don'?t|do not|never) (?:message|text|msg|contact|sms|call) me",
    r"no more (?:messages|msgs|texts)", r"leave me alone",
    r"(?:message|msg|msj|sms)s? (?:mat|na|nahi) (?:bhejo|bhejna|karo|kare)",
    r"(?:message|msg|sms)s? (?:(?:karna|bhejna) )?band (?:karo|kar do|kijiye)",
    r"bhejna band",
    r"mujhe (?:message|msg) mat",
    r"(?:don'?t|do not) send (?:me )?(?:any ?more |any |more )?(?:messages|msgs|texts|sms)",
    # "Don't send messages" in Tamil. The message word is required: "don't send the parcel"
    # is a return, not an opt-out.
    r"(?:message|msg|sms)s? anupp?aa?(?:th|dh)\w*",
    r"(?:மெசேஜ்|செய்தி|எஸ்எம்எஸ்)\s*(?:எதுவும்\s*)?அனுப்பாத",
    r"எனக்கு\s+எதுவும்\s+அனுப்பாத",  # "don't send me anything"
    "मैसेज मत", "मैसेज बंद", "मैसेज न भेज", "संदेश मत", "संदेश बंद", "संदेश न भेज", "भेजना बंद",
    "மெசேஜ் அனுப்ப வேண்டாம்", "செய்தி அனுப்ப வேண்டாம்", "மெசேஜ் வேண்டாம்", "நிறுத்து",
)  # fmt: skip
# Ambiguous on their own (opt out), but abuse when an insult comes with them.
_SOFT_OPT_OUT = _any(
    r"(?:don'?t|do not|stop) (?:disturb|bother|irritate|annoy)(?:ing)? me",
    r"pareshaa?n (?:mat|na) kar\w*", r"tang (?:mat|na) kar\w*",
    "परेशान मत करो", "परेशान न करो", "तंग मत करो",
    "தொல்லை செய்யாதீர்கள்", "தொல்லை செய்யாதே", "தொந்தரவு செய்யாதீர்கள்", "தொந்தரவு செய்யாதே",
)  # fmt: skip

_ABUSE = _any(
    # English
    r"idiots?", r"stupid", r"morons?", r"bastards?", r"bloody",
    r"useless (?:people|fellows?|idiots?)", r"shut up", r"go to hell", r"f+u+c*k+\w*",
    r"f\*+k\w*", r"fck\w*", r"wtf", r"bullshit", r"shit",
    r"stop wasting my time", r"get lost", r"damn you", r"screw you", r"nonsense people",
    # Hinglish
    r"pagal", r"bewa?ko+f", r"bekaa?r", r"kamine?a?", r"kutt?[ae]", r"saa?la", r"haraa?mi",
    r"gadh[ae]", r"chutiya\w*", r"bhosd\w*", r"madarchod", r"behenchod", r"bc", r"mc",
    r"dimaa?g mat kha\w*", r"bakwaa?s", r"ullu",
    # Hindi
    "पागल", "बेवकूफ", "बेकार", "कमीन", "कुत्त", "साला", "साले", "हरामी", "गधे", "गधा", "बकवास",
    "उल्लू", "दिमाग मत खा",
    # Tamil
    "பயனற்ற", "முட்டாள்", "லூசு", "நாயே", "பைத்தியம்", "மடையன்", "போடா", "போடி",
)  # fmt: skip


def _words(text: str) -> list[str]:
    return [w for w in _SPLIT.split(text.lower()) if w]


def screen(text: str) -> Screen:
    words = [w for w in _words(text) if w not in _POLITE]
    if " ".join(words) in _BARE_OPT_OUT:
        return Screen.OPT_OUT
    if _OPT_OUT.search(text):
        return Screen.OPT_OUT
    if _ABUSE.search(text):
        return Screen.ABUSE
    if _SOFT_OPT_OUT.search(text):
        return Screen.OPT_OUT
    return Screen.CLEAR
