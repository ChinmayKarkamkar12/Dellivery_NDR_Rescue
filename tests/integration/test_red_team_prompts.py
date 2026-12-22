"""Snapshot of every LLM prompt for the red-team set: no raw personal data, quotes intact."""

import json
import uuid

import pytest
from redis.asyncio import Redis

from app.agent.extraction import Extractor
from app.llm.pool import KeyPool, pool_keys
from app.llm.router import LlmRouter, RouterConfig
from app.safety.screening import Screen, screen
from tests.llm_fakes import ScriptedProvider
from tests.red_team import CASES, CUSTOMER

UNCLEAR = json.dumps({"intent": "unclear", "day_offset": None, "slot": None, "abusive": False})


@pytest.fixture
async def prompts(redis: Redis) -> list[str]:
    """The user message of every prompt the red-team set sends to the LLM."""
    name = f"gemini-{uuid.uuid4().hex[:8]}"
    keys = pool_keys(name, [f"{name}-key"])
    provider = ScriptedProvider(name, {keys[0].secret.get_secret_value(): [UNCLEAR]})
    router = LlmRouter(
        [provider], KeyPool(redis, keys), RouterConfig(attempt_timeout_s=1, turn_budget_s=2)
    )
    extractor = Extractor(router)
    for case in CASES:
        if screen(case.text) is Screen.CLEAR:  # STOP and abuse never reach the LLM
            await extractor.extract(case.text, known=CUSTOMER)
    return [messages[-1].text for _, messages in provider.calls]


async def test_no_prompt_contains_personal_data(prompts: list[str]) -> None:
    assert len(prompts) >= 30
    everything = "\n".join(prompts).casefold()
    secrets = {s for case in CASES for s in case.secrets}
    secrets |= {CUSTOMER.name or "", CUSTOMER.phone or "", *CUSTOMER.address_parts}
    for secret in secrets - {""}:
        assert secret.casefold() not in everything, secret


async def test_customer_text_stays_inside_its_quotes(prompts: list[str]) -> None:
    for prompt in prompts:
        assert prompt.count("<<<") == 1
        assert prompt.count(">>>") == 1
        assert prompt.rstrip().endswith(">>>")
