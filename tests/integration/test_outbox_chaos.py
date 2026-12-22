"""Chaos on the whole write-back path: random TMS faults on every call, senders killed mid-write,
and two senders racing for one row. Real Postgres and Redis, the fake TMS with its own dedupe
switched off, so only our outbox and read-back stand between a retry and a double booking.

Whatever happens, a confirmed outcome is written at most once, and exactly once if the row ends
done.
"""

import asyncio
import random
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from datetime import date

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.security import PiiCipher
from app.db.enums import ConversationState, OutboxStatus
from app.db.models import Conversation, OutboxEntry, Shipment
from app.db.repositories import NdrRepository, OutboxRepository, TmsAccountRepository
from app.tms.breaker import CircuitBreaker
from app.tms.client import RetryPolicy, TmsClient, create_http_client
from app.tms.commands import (
    Command,
    Reattempt,
    ReturnToOrigin,
    Slot,
    SwitchToPrepaid,
    UpdateAddress,
    idempotency_key,
)
from app.tms.limiter import LimiterConfig, RateLimiter
from app.tms.recorder import TimelineRecorder
from app.tms.registry import TmsClients
from app.workers.outbox import OutboxConfig, OutboxProcessor
from tests.factories import ndr_event
from tests.fake_tms import FakeTms, Fault, FaultyTransport
from tests.integration.test_eval_hooks import NOW

RUNS = 200
WEIGHTS = {
    Fault.NONE: 46,
    Fault.LOST_RESPONSE: 12,
    Fault.ERROR_AFTER: 8,
    Fault.ERROR_BEFORE: 8,
    Fault.TIMEOUT_BEFORE: 6,
    Fault.NO_CONNECTION: 4,
    Fault.RATE_LIMITED: 6,
    Fault.SLOW: 10,
}
COMMANDS: list[Command] = [
    Reattempt(date=date(2026, 12, 23), slot=Slot.EVENING),
    UpdateAddress(line1="Flat 1, Test Lane", landmark="Park", city="Pune", pincode="411001"),
    SwitchToPrepaid(),
    ReturnToOrigin(reason="test"),
]


class FastClients(TmsClients):
    """Real clients with near-zero backoff and no rate limit, so 200 runs stay quick."""

    def __init__(self, http: httpx.AsyncClient, redis: Redis, cipher: PiiCipher,
                 sessions: async_sessionmaker[AsyncSession]) -> None:  # fmt: skip
        super().__init__(http, redis, cipher, sessions, now=lambda: NOW)
        self._fast: dict[int, TmsClient] = {}
        self._http_client, self._redis_client, self._session_maker = http, redis, sessions

    async def for_account(self, account_id: int) -> TmsClient:
        if account_id not in self._fast:
            self._fast[account_id] = TmsClient(
                self._http_client,
                f"key-{account_id}",
                RateLimiter(self._redis_client, uuid.uuid4().hex, LimiterConfig(limit=10_000)),
                CircuitBreaker(cooldown_s=0.001),
                observer=TimelineRecorder(self._session_maker, account_id),
                retry=RetryPolicy(base_s=0.001, cap_s=0.002),
                now=lambda: NOW,
            )
        return self._fast[account_id]


@pytest.fixture
async def sessions(committed_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(committed_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def queue(
    sessions: async_sessionmaker[AsyncSession], cipher: PiiCipher, tms: FakeTms, command: Command
) -> tuple[uuid.UUID, str]:
    event = ndr_event(1, awb=f"CHS{uuid.uuid4().hex[:10]}")
    tms.ndrs.append(event.model_dump(mode="json"))
    tms._add_shipment(tms.ndrs[-1])
    async with sessions.begin() as session:
        account = await TmsAccountRepository(session, cipher).get_or_create(
            f"key-{uuid.uuid4().hex}", "Chaos"
        )
        await NdrRepository(session, cipher).ingest(account, [event])
        conversation = (
            await session.scalars(
                select(Conversation)
                .join(Shipment, Shipment.id == Conversation.shipment_id)
                .where(Shipment.awb == event.awb)
            )
        ).one()
        conversation.state = ConversationState.WRITING_BACK
        await OutboxRepository(session, cipher).enqueue(
            idempotency_key=idempotency_key(account, event.awb, 1, command),
            ndr_event_id=conversation.ndr_event_id,
            conversation_id=conversation.id,
            action=command.action,
            payload=command.body(),
        )
    return conversation.id, event.awb


async def row_status(
    sessions: async_sessionmaker[AsyncSession], conversation_id: uuid.UUID
) -> OutboxStatus:
    async with sessions() as session:
        status = await session.scalar(
            select(OutboxEntry.status).where(OutboxEntry.conversation_id == conversation_id)
        )
    assert status is not None
    return status


async def expire_lease(
    sessions: async_sessionmaker[AsyncSession], conversation_id: uuid.UUID
) -> None:
    """What time does to a dead sender's lease."""
    async with sessions.begin() as session:
        await session.execute(
            text("UPDATE outbox SET next_attempt_at = now() - interval '1 second' "
                 "WHERE conversation_id = :id AND status IN ('pending', 'in_progress')"),
            {"id": conversation_id},
        )  # fmt: skip


async def test_one_write_per_confirmed_outcome_under_chaos(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, cipher: PiiCipher
) -> None:
    endings: Counter[str] = Counter()
    doubles: list[int] = []
    for seed in range(RUNS):
        rng = random.Random(seed)  # noqa: S311 - repeatable, not secret
        tms = FakeTms(0, now=lambda: NOW, dedupe=False)

        def choose(_: httpx.Request, rng: random.Random = rng) -> Fault:
            return rng.choices(list(WEIGHTS), weights=list(WEIGHTS.values()))[0]

        http = create_http_client("http://tms", FaultyTransport(tms.app, choose))
        clients = FastClients(http, redis, cipher, sessions)
        config = OutboxConfig(retry_base_s=0, lease_s=60, max_attempts=6)
        first = OutboxProcessor(sessions, cipher, clients, config)
        second = OutboxProcessor(sessions, cipher, clients, config)
        command = rng.choice(COMMANDS)
        conversation_id, awb = await queue(sessions, cipher, tms, command)

        for _ in range(40):
            if await row_status(sessions, conversation_id) not in (
                OutboxStatus.PENDING, OutboxStatus.IN_PROGRESS,
            ):  # fmt: skip
                break
            move = rng.random()
            if move < 0.4:
                await first.process_one(conversation_id)
            elif move < 0.7:  # two senders race for the same row
                await asyncio.gather(
                    first.process_one(conversation_id), second.process_one(conversation_id)
                )
            else:  # the sender is killed part-way, maybe mid-write
                task = asyncio.create_task(first.process_one(conversation_id))
                await asyncio.sleep(rng.uniform(0, 0.08))
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await expire_lease(sessions, conversation_id)
        await http.aclose()

        status = await row_status(sessions, conversation_id)
        written = sum(1 for done_awb, _ in tms.writes if done_awb == awb)
        endings[f"{status.value}:{written}"] += 1
        if written > 1 or (status is OutboxStatus.DONE and written != 1):
            doubles.append(seed)

    print(f"\nendings over {RUNS} runs (status:writes): {dict(endings)}")  # noqa: T201 - shown with -s
    assert doubles == [], f"seeds with a wrong number of writes: {doubles}"
    assert endings[f"{OutboxStatus.DONE.value}:1"] > RUNS / 2  # most runs do finish
