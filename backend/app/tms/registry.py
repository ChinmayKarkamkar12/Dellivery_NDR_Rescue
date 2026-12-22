"""One TmsClient per TMS key, shared by everything in this process.

The rate limit lives in Redis, keyed by a hash of the API key, so every process and every
caller using one key shares one budget. The breaker is per process.
"""

from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import PiiCipher
from app.db.models import TmsAccount
from app.tms.breaker import CircuitBreaker
from app.tms.client import TmsClient
from app.tms.limiter import RateLimiter
from app.tms.recorder import TimelineRecorder


class TmsClients:
    def __init__(
        self,
        http: httpx.AsyncClient,
        redis: Redis,
        cipher: PiiCipher,
        sessions: async_sessionmaker[AsyncSession],
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._now = now
        self._http = http
        self._redis = redis
        self._cipher = cipher
        self._sessions = sessions
        self._clients: dict[int, TmsClient] = {}

    def for_key(self, api_key: str, account_id: int | None = None) -> TmsClient:
        """A client for a key; give the account id once known, so calls reach the timeline."""
        if account_id is not None and account_id in self._clients:
            return self._clients[account_id]
        ref = self._cipher.api_key_hash(api_key)
        client = TmsClient(
            self._http,
            api_key,
            RateLimiter(self._redis, ref),
            CircuitBreaker(),
            observer=TimelineRecorder(self._sessions, account_id) if account_id else None,
            now=self._now,
        )
        if account_id is not None:
            self._clients[account_id] = client
        return client

    async def for_account(self, account_id: int) -> TmsClient:
        if account_id in self._clients:
            return self._clients[account_id]
        async with self._sessions() as session:
            encrypted = await session.scalar(
                select(TmsAccount.api_key_encrypted).where(TmsAccount.id == account_id)
            )
        if encrypted is None:
            raise LookupError(f"no TMS account {account_id}")
        return self.for_key(self._cipher.decrypt(encrypted), account_id)
