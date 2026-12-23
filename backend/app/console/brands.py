"""Reading and changing brand settings, with a record of every change."""

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.brand import FALLBACK_LANGUAGES, OPTIONAL_ACTIONS
from app.db.enums import Action, Language, Tone
from app.db.models import Brand, BrandConfigChange

HISTORY = 20


class BrandSettings(BaseModel):
    """What a person may set. Anything else about a brand is not theirs to change."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    display_name: Annotated[str | None, Field(max_length=60)] = None
    tone: Tone = Tone.FRIENDLY
    optional_actions: list[Action] = Field(default_factory=lambda: sorted(OPTIONAL_ACTIONS))
    languages: list[Language] = Field(default_factory=lambda: list(Language), min_length=1)
    max_reattempt_days: int = Field(default=3, ge=1, le=3)  # the courier books 3 days ahead
    reminder_delay_s: int | None = Field(default=None, ge=60, le=86_400)

    @field_validator("display_name")
    @classmethod
    def _plain_name(cls, value: str | None) -> str | None:
        # It goes into customer messages, so no braces or line breaks.
        if value and any(char in value for char in "{}<>\n\r"):
            raise ValueError("Use letters, numbers and simple punctuation only")
        return value or None

    @field_validator("optional_actions")
    @classmethod
    def _only_optional(cls, value: list[Action]) -> list[Action]:
        if not set(value) <= OPTIONAL_ACTIONS:
            raise ValueError("Only online payment and returns can be switched")
        return sorted(set(value))

    @field_validator("languages")
    @classmethod
    def _has_a_fallback(cls, value: list[Language]) -> list[Language]:
        if not set(value) & set(FALLBACK_LANGUAGES):
            raise ValueError("Keep English or Hindi: other languages fall back to them")
        return [language for language in Language if language in value]


def settings_of(brand: Brand) -> BrandSettings:
    return BrandSettings(
        display_name=brand.display_name,
        tone=brand.tone,
        optional_actions=[a for a in OPTIONAL_ACTIONS if a.value in brand.allowed_actions],
        languages=[Language(value) for value in brand.languages],
        max_reattempt_days=brand.max_reattempt_days,
        reminder_delay_s=brand.reminder_delay_s,
    )


async def all_brands(session: AsyncSession) -> list[dict[str, Any]]:
    found = await session.scalars(select(Brand).order_by(Brand.name))
    return [
        {"id": brand.id, "name": brand.name, **settings_of(brand).model_dump(mode="json")}
        for brand in found
    ]


async def change(session: AsyncSession, brand_id: int, new: BrandSettings, user: str) -> bool:
    """Save and log, in the caller's transaction. False if there is no such brand."""
    brand = await session.get(Brand, brand_id, with_for_update=True)
    if brand is None:
        return False
    before = settings_of(brand).model_dump(mode="json")
    after = new.model_dump(mode="json")
    if before == after:
        return True
    brand.display_name = new.display_name
    brand.tone = new.tone
    fixed = [a.value for a in Action if a not in OPTIONAL_ACTIONS]
    brand.allowed_actions = fixed + [a.value for a in new.optional_actions]
    brand.languages = [language.value for language in new.languages]
    brand.max_reattempt_days = new.max_reattempt_days
    brand.reminder_delay_s = new.reminder_delay_s
    session.add(BrandConfigChange(brand_id=brand.id, changed_by=user, before=before, after=after))
    return True


async def history(session: AsyncSession, brand_id: int) -> list[dict[str, Any]]:
    found = await session.scalars(
        select(BrandConfigChange)
        .where(BrandConfigChange.brand_id == brand_id)
        .order_by(BrandConfigChange.id.desc())
        .limit(HISTORY)
    )
    return [
        {"at": c.created_at, "by": c.changed_by, "before": c.before, "after": c.after}
        for c in found
    ]
