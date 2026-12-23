"""The extractor end to end: rules, masking, the router, and the rules fallback."""

import json
import uuid
from datetime import date

from redis.asyncio import Redis

from app.agent.extraction import Extractor
from app.agent.intents import Intent
from app.db.enums import ReasonCode
from app.llm.pool import KeyPool, pool_keys
from app.llm.router import LlmRouter, RouterConfig
from app.llm.types import CallStatus, ProviderError
from app.tms.commands import Slot
from tests.llm_fakes import ScriptedProvider, Step

FAST = RouterConfig(attempt_timeout_s=1.0, turn_budget_s=2.0, min_attempt_s=0.1)


def reading(
    intent: str, day: int | None = None, slot: str | None = None, abusive: bool = False
) -> str:
    return json.dumps({"intent": intent, "day_offset": day, "slot": slot, "abusive": abusive})


def setup(redis: Redis, steps: list[Step]) -> tuple[Extractor, ScriptedProvider]:
    name = f"gemini-{uuid.uuid4().hex[:8]}"
    keys = pool_keys(name, [f"{name}-key"])
    provider = ScriptedProvider(name, {keys[0].secret.get_secret_value(): steps})
    return Extractor(LlmRouter([provider], KeyPool(redis, keys), FAST)), provider


def sent_text(provider: ScriptedProvider) -> str:
    return "\n".join(message.text for _, messages in provider.calls for message in messages)


async def test_the_llm_reads_intent_day_and_slot(redis: Redis) -> None:
    extractor, provider = setup(redis, [reading("reattempt", 4, "evening")])

    result = await extractor.extract(
        "Please come on Saturday after 6",
        reason=ReasonCode.CUSTOMER_NOT_REACHABLE,
        today=date(2026, 12, 22),
    )

    assert (result.intent, result.day_offset, result.slot) == (Intent.REATTEMPT, 4, Slot.EVENING)
    assert result.source == "llm"
    assert result.completion is not None
    assert result.completion.served_by is not None
    prompt = sent_text(provider)
    assert "Today is Tuesday 22 December 2026." in prompt
    assert "could not reach the customer" in prompt


async def test_the_llm_never_sees_the_address_or_phone(redis: Redis) -> None:
    extractor, provider = setup(redis, [reading("address_update")])
    text = (
        "Address galat hai, call 98765 43210. Flat 9, Rose Villa, Green Park, "
        "Hanuman mandir ke paas, pin 110016"
    )

    result = await extractor.extract(text)

    assert result.intent is Intent.ADDRESS_UPDATE
    # The address comes from the rules, not the LLM.
    assert (result.address_line1, result.landmark, result.pincode) == (
        "Flat 9, Rose Villa, Green Park",
        "Hanuman mandir",
        "110016",
    )
    prompt = sent_text(provider)
    for secret in ("98765", "43210", "Flat 9", "Rose Villa", "Green Park", "Hanuman", "110016"):
        assert secret not in prompt


async def test_yes_and_bare_pincodes_never_reach_the_llm(redis: Redis) -> None:
    extractor, provider = setup(redis, [reading("unclear")])

    yes = await extractor.extract("Haan sahi hai")
    pincode = await extractor.extract("Sorry, 560038 hai")

    assert (yes.intent, yes.source, yes.completion) == (Intent.CONFIRM_YES, "rules", None)
    assert (pincode.intent, pincode.pincode, pincode.source) == (
        Intent.ADDRESS_UPDATE,
        "560038",
        "rules",
    )
    assert provider.calls == []


async def test_rules_take_over_when_no_llm_answers(redis: Redis) -> None:
    down = ProviderError(CallStatus.SERVER_ERROR, "http 503")
    extractor, _ = setup(redis, [down])

    result = await extractor.extract("kal shaam ko bhej do")

    assert (result.intent, result.day_offset, result.slot) == (Intent.REATTEMPT, 1, Slot.EVENING)
    assert result.source == "rules_fallback"
    assert result.completion is not None
    assert [c.status for c in result.completion.calls] == [CallStatus.SERVER_ERROR]


async def test_an_impossible_reading_is_repaired_then_dropped(redis: Redis) -> None:
    """A day 90 days away fails validation twice, so the rules' reading is used."""
    extractor, provider = setup(redis, [reading("reattempt", 90, "evening")])

    result = await extractor.extract("parso shaam")

    assert (result.source, result.day_offset) == ("rules_fallback", 2)
    assert len(provider.calls) == 2  # the answer and one repair


async def test_a_day_or_time_the_rules_are_sure_of_beats_the_llm(redis: Redis) -> None:
    today = date(2026, 12, 22)
    extractor, _ = setup(redis, [reading("reattempt", 2, "morning")])
    result = await extractor.extract("kal shaam ko bhej do", today=today)
    assert (result.source, result.day_offset, result.slot) == ("llm", 1, Slot.EVENING)

    extractor, _ = setup(redis, [reading("reattempt", 1, "evening")])
    late = await extractor.extract("tomorrow at 10 pm", today=today)
    assert (late.day_offset, late.slot, late.out_of_hours) == (1, None, True)


async def test_the_llm_decides_when_the_rules_find_two_days(redis: Redis) -> None:
    extractor, _ = setup(redis, [reading("reattempt", 2, None)])
    result = await extractor.extract("kal nahi to parso bhi chalega", today=date(2026, 12, 22))
    assert (result.source, result.day_offset) == ("llm", 2)


async def test_without_keys_the_rules_answer_everything() -> None:
    result = await Extractor(None).extract("UPI se pay karunga")
    assert (result.intent, result.source) == (Intent.PREPAID, "rules")


async def test_the_four_core_flows_work_on_rules_alone() -> None:
    """Each flow from first message to confirmation, as if every LLM were down."""
    extractor = Extractor(None)
    flows = [
        ("Not home today, deliver tomorrow morning", Intent.REATTEMPT),
        ("Wrong address. House 7, MG Road, near City Mall, pincode 560038", Intent.ADDRESS_UPDATE),
        ("no cash right now, can I pay online?", Intent.PREPAID),
        ("I never ordered this, send it back", Intent.RTO),
    ]
    for first, intent in flows:
        opening = await extractor.extract(first)
        confirmation = await extractor.extract("yes, correct")
        assert opening.intent is intent, first
        assert confirmation.intent is Intent.CONFIRM_YES


async def test_a_model_that_cannot_tell_does_not_erase_what_the_rules_read(redis: Redis) -> None:
    extractor, _ = setup(redis, [reading("unclear")])

    result = await extractor.extract("நான் ஜிபே பண்றேன்", today=date(2026, 12, 22))

    assert result.intent is Intent.PREPAID
