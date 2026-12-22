"""Random faults on every call. Whatever happens, one decision is one write."""

import random

import httpx
import pytest
from redis.asyncio import Redis

from app.tms.commands import idempotency_key
from app.tms.errors import TmsUnavailable, TmsWriteUnconfirmed
from tests.fake_tms import FakeTms, Fault
from tests.tms_fixtures import BOOKING, NOW, Harness

RUNS = 200
WEIGHTS = {
    Fault.NONE: 40,
    Fault.LOST_RESPONSE: 20,
    Fault.ERROR_AFTER: 10,
    Fault.ERROR_BEFORE: 10,
    Fault.TIMEOUT_BEFORE: 8,
    Fault.NO_CONNECTION: 6,
    Fault.RATE_LIMITED: 6,
}


@pytest.mark.parametrize("dedupe", [True, False], ids=["tms-dedupes", "read-back-alone"])
async def test_exactly_one_write_per_decision(redis: Redis, dedupe: bool) -> None:
    calls_needed = []
    for seed in range(RUNS):
        rng = random.Random(seed)  # noqa: S311 - repeatable, not secret

        def choose(_: httpx.Request, rng: random.Random = rng) -> Fault:
            return rng.choices(list(WEIGHTS), weights=list(WEIGHTS.values()))[0]

        fake = FakeTms(1, dedupe=dedupe, now=lambda: NOW)
        tms = Harness(redis, fake, choose)
        key = idempotency_key(1, "AWB1", 1, BOOKING)
        maybe_sent = False
        calls = 0
        while True:  # what the outbox worker will do
            calls += 1
            assert calls < 50, f"seed {seed} never finished"
            try:
                await tms.client.write("AWB1", BOOKING, key, maybe_sent=maybe_sent)
                break
            except TmsWriteUnconfirmed:
                maybe_sent = True
            except TmsUnavailable:
                pass
        await tms.http.aclose()
        calls_needed.append(calls)
        assert fake.writes == [("AWB1", "reattempt")], f"seed {seed}"
        assert fake.seen_keys["AWB1"] == {key}
    assert max(calls_needed) > 1  # the faults were hard enough to need more than one call
