"""The keyword list catches the common ways of saying stop. The model catches the rest."""

from collections.abc import AsyncIterator

import httpx
import pytest
from redis.asyncio import Redis

from app.core.settings import Settings
from app.db.enums import ConversationState
from app.main import create_app
from app.safety.screening import Screen, screen
from tests.conftest import ClientFactory
from tests.fake_tms import FakeTms
from tests.integration.test_eval_hooks import NOW, Hooks, eval_settings
from tests.integration.test_extraction import reading, setup

# Nothing in the list matches this.
ASKS_TO_STOP = "I would rather not hear from you people again"


@pytest.fixture
async def hooks(
    settings: Settings, committed_url: str, client_for: ClientFactory, redis: Redis
) -> AsyncIterator[Hooks]:
    tms = FakeTms(0, now=lambda: NOW)
    app = create_app(
        eval_settings(settings, committed_url),
        tms_transport=httpx.ASGITransport(app=tms.app),
        now=lambda: NOW,
    )
    async with client_for(app) as client:
        extractor, _ = setup(redis, [reading("opt_out")])
        app.state.orchestrator._extractor = extractor
        yield Hooks(client, tms, committed_url)


async def test_a_model_reading_of_stop_opts_the_customer_out(hooks: Hooks) -> None:
    assert screen(ASKS_TO_STOP) is Screen.CLEAR
    awb = hooks.ndr("CUSTOMER_NOT_REACHABLE")
    conversation_id, _ = await hooks.start(awb)

    confirmation = await hooks.say(conversation_id, ASKS_TO_STOP)
    after = await hooks.say(conversation_id, "hello?")

    conversation, _ = await hooks.conversation(conversation_id)
    assert conversation.state is ConversationState.OPTED_OUT
    assert len(confirmation) == 1
    assert after == []
    assert hooks.tms.writes == [(awb, "opt-out")]
