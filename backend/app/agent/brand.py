"""What one brand lets the agent do and how it speaks. The defaults are the plain agent.

Only online payment and returns can be switched off: every playbook needs a new delivery, an
address correction can be the only way to deliver at all, and stopping messages is the
customer's right. So no setting can leave a conversation with nothing to offer.
"""

from dataclasses import dataclass

from app.db.enums import Action, Language, Tone
from app.tms.dates import MAX_DAYS_AHEAD

OPTIONAL_ACTIONS = frozenset({Action.PREPAID, Action.RTO})
ALL_ACTIONS = frozenset(Action)
# One of these must be spoken: they are where an unsupported language falls back to.
FALLBACK_LANGUAGES = (Language.EN, Language.HI)


@dataclass(frozen=True)
class BrandRules:
    tone: Tone = Tone.FRIENDLY
    allowed: frozenset[Action] = ALL_ACTIONS
    languages: frozenset[Language] = frozenset(Language)
    max_days: int = MAX_DAYS_AHEAD
    display_name: str | None = None
    reminder_delay_s: int | None = None  # None: the deployment's default

    @property
    def restricted(self) -> bool:
        return not self.allowed >= OPTIONAL_ACTIONS

    def language(self, wanted: Language) -> Language:
        if wanted in self.languages:
            return wanted
        return next((one for one in FALLBACK_LANGUAGES if one in self.languages), Language.EN)


DEFAULT_RULES = BrandRules()
