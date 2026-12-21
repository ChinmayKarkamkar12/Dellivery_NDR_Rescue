"""Turn every new NDR in the TMS into one conversation."""

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.core.security import PiiCipher
from app.db.repositories import NdrRepository, TmsAccountRepository
from app.tms.errors import TmsError
from app.tms.models import NdrEventPayload
from app.tms.sync import NdrFeed
from app.workers.wake import WakeSignal

logger = get_logger(__name__)


@dataclass(frozen=True)
class PollerConfig:
    check_every_s: float = 30  # usually one call each
    sweep_every_s: int = 1800  # one call per 50 open NDRs
    min_gap_s: float = 5  # between checks, however many webhooks arrive
    retry_after_s: float = 10


class NdrPoller:
    """A frequent check for new NDRs, plus an occasional sweep of the whole list as a safety net."""

    def __init__(
        self,
        feed: NdrFeed,
        wake: WakeSignal,
        sessions: async_sessionmaker[AsyncSession],
        cipher: PiiCipher,
        api_key: str,
        config: PollerConfig | None = None,
    ) -> None:
        self._feed = feed
        self._wake = wake
        self._sessions = sessions
        self._cipher = cipher
        self._api_key = api_key
        self._config = config or PollerConfig()
        self._account: int | None = None

    async def run(self) -> None:
        """Runs until cancelled. An outage of the TMS, Postgres or Redis only delays it."""
        next_check = 0.0
        while True:
            try:
                sweeping = await self._feed.sweep_due()
                if sweeping:
                    # First, so on an empty database the check below finds the last page known.
                    await self.sweep_page()
                if time.monotonic() >= next_check:
                    await self.check()
                    next_check = time.monotonic() + self._config.check_every_s
                    await asyncio.sleep(0 if sweeping else self._config.min_gap_s)
                if not sweeping and await self._wake.wait(next_check - time.monotonic()):
                    next_check = 0
            except (TmsError, SQLAlchemyError, RedisError, OSError) as error:
                logger.error("ndr_poll_failed", error=type(error).__name__)
                await asyncio.sleep(self._config.retry_after_s)

    async def check(self) -> int:
        """Store the NDRs added since the last look. Returns how many."""
        events = await self._feed.new_at_end(self._unseen)
        new = await self._store(events)
        if new:
            newest = max(event.attempted_at for event in events)
            age = (datetime.now(UTC) - newest).total_seconds()
            logger.info("ndrs_ingested", source="check", new=new, newest_age_s=round(age, 1))
        return new

    async def sweep_page(self) -> bool:
        """Do one page of the sweep. Returns True once the sweep is finished."""
        finished = await self._feed.sweep_page(self._store_swept, self._config.sweep_every_s)
        if finished:
            logger.info("ndr_sweep_finished")
        return finished

    async def _store_swept(self, events: Sequence[NdrEventPayload]) -> None:
        if new := await self._store(events):
            logger.info("ndrs_ingested", source="sweep", new=new)

    async def _unseen(self, events: Sequence[NdrEventPayload]) -> list[NdrEventPayload]:
        account = await self._account_id()
        async with self._sessions.begin() as session:
            return await NdrRepository(session, self._cipher).unseen(account, events)

    async def _store(self, events: Sequence[NdrEventPayload]) -> int:
        account = await self._account_id()
        async with self._sessions.begin() as session:
            return await NdrRepository(session, self._cipher).ingest(account, events)

    async def _account_id(self) -> int:
        if self._account is None:
            async with self._sessions.begin() as session:
                accounts = TmsAccountRepository(session, self._cipher)
                account = await accounts.get_or_create(self._api_key, label="Main")
            self._account = account  # only once it is really stored
        return self._account
