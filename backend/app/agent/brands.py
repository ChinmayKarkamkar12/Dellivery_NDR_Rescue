"""A brand's stored settings as the rules the agent follows."""

from app.agent.brand import ALL_ACTIONS, OPTIONAL_ACTIONS, BrandRules
from app.db.enums import Action, Language
from app.db.models import Brand


def rules_of(brand: Brand) -> BrandRules:
    stored = {Action(value) for value in brand.allowed_actions}
    return BrandRules(
        tone=brand.tone,
        allowed=(ALL_ACTIONS - OPTIONAL_ACTIONS) | (stored & OPTIONAL_ACTIONS),
        languages=frozenset(Language(value) for value in brand.languages),
        max_days=brand.max_reattempt_days,
        display_name=brand.display_name,
        reminder_delay_s=brand.reminder_delay_s,
    )
