"""Build a TmsClient that talks to the fake, with waits short enough for tests."""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime

import httpx
from redis.asyncio import Redis

from app.tms.breaker import CircuitBreaker
from app.tms.client import CallRecord, Observer, RetryPolicy, TmsClient, create_http_client
from app.tms.commands import Reattempt, Slot
from app.tms.limiter import LimiterConfig, RateLimiter
from tests.fake_tms import FakeTms, Fault, FaultyTransport, script

# A Monday, so the next three days are all allowed.
NOW = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
BOOKING = Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING)


class Harness:
    def __init__(
        self,
        redis: Redis,
        fake: FakeTms | None = None,
        choose: Callable[[httpx.Request], Fault] | None = None,
        *,
        observer: Observer | None = None,
        breaker: CircuitBreaker | None = None,
        limiter: RateLimiter | None = None,
        now: datetime = NOW,
    ) -> None:
        self.fake = fake or FakeTms(now=lambda: NOW)
        self.transport = FaultyTransport(self.fake.app, choose or script())
        self.records: list[CallRecord] = []
        self._extra = observer
        self.http = create_http_client("http://tms", self.transport)
        self.client = TmsClient(
            self.http,
            "key",
            limiter or RateLimiter(redis, uuid.uuid4().hex, LimiterConfig(limit=10_000)),
            breaker or CircuitBreaker(cooldown_s=0.001),
            observer=self._observe,
            retry=RetryPolicy(base_s=0.001, cap_s=0.002),
            now=lambda: now,
        )

    async def _observe(self, record: CallRecord) -> None:
        self.records.append(record)
        if self._extra:
            await self._extra(record)

    @property
    def methods(self) -> list[str]:
        return [method for method, _, _ in self.transport.requests]
