"""Which language a customer is writing in, so replies follow them."""

import re

from app.db.enums import Language

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_WORD = re.compile(r"[a-z']+")

# Common romanised Hindi words that are not also English words.
_HINGLISH = {
    "haan", "han", "nahi", "nahin", "kal", "parso", "aaj", "subah", "shaam", "sham", "dopahar",
    "bhej", "bhejo", "bhejna", "bhej do", "chahiye", "karo", "kar", "kariye", "dijiye", "hai",
    "hoon", "hu", "tha", "thi", "mera", "meri", "mujhe", "aap", "aapka", "ghar", "ke", "ki",
    "ko", "mein", "se", "par", "paas", "wapas", "vapas", "theek", "thik", "accha", "acha",
    "bhai", "bhaiya", "ji", "kya", "kyun", "kaise", "abhi", "baad", "baje", "lena", "dena",
    "galat", "sahi", "pata", "batao", "bolo", "mat", "band", "paisa", "paise",
}  # fmt: skip
# Romanised Tamil.
_TANGLISH = {
    "naalai", "naalaikku", "indru", "inniku", "kaalai", "maalai", "mathiyam", "venum",
    "vendam", "illa", "illai", "sari", "seri", "anuppunga", "anuppu", "vanga", "romba",
    "nandri", "enna", "ennoda", "veedu", "panam", "saayangalam", "sayangalam", "manikku",
    "mani", "vaanga", "panren", "pannuren", "pannunga", "panunga", "panni", "pannalam",
    "irukku", "iruken", "irukken", "kudunga", "naan", "unga", "enakku", "eppo", "inga", "anga",
    "aama", "aamam", "venaam", "nalaiku", "nalaikku", "naalaiku", "la",
    "anna", "akka", "kaasu", "vandhu", "varen", "varuven", "thirumba", "marunaal",
}  # fmt: skip
_ENGLISH = {
    "the", "please", "deliver", "delivery", "tomorrow", "today", "morning", "evening",
    "afternoon", "want", "address", "is", "my", "i", "it", "can", "you", "pay", "online",
    "return", "order", "near", "time", "come", "send", "will", "not", "don't", "didn't",
    "after", "next", "day", "need", "would", "like", "cash", "ready", "home", "at", "on",
}  # fmt: skip


def detect(text: str) -> Language | None:
    """The language of `text`, or None when it is too short to tell ("ok", "yes", "560038")."""
    if _TAMIL.search(text):
        return Language.TA
    if _DEVANAGARI.search(text):
        return Language.HI
    words = _WORD.findall(text.lower())
    if not words:
        return None
    tanglish = sum(word in _TANGLISH for word in words)
    hinglish = sum(word in _HINGLISH for word in words)
    english = sum(word in _ENGLISH for word in words)
    if tanglish > hinglish:  # a tie is Hinglish: "la do" is Hindi too
        return Language.TA
    if hinglish and hinglish >= english / 2:
        return Language.HINGLISH
    if english >= 2 or (english and len(words) <= 2 and not hinglish):
        return Language.EN
    return None
