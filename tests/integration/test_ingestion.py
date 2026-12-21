import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import pytest
from alembic import command
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.security import PiiCipher
from app.core.settings import Settings
from app.db.enums import TimelineEventType
from app.db.models import Conversation, Shipment, TimelineEvent
from app.db.repositories import ConversationRepository, NdrRepository
from app.main import create_app
from app.tms.models import NdrEventPayload
from app.tms.sync import NdrFeed
from app.workers.poller import NdrPoller, PollerConfig
from app.workers.wake import WakeSignal
from tests.conftest import ClientFactory
from tests.factories import ndr_event
from tests.fake_tms import FakeTms, Fault, script
from tests.integration.conftest import alembic_config
from tests.tms_fixtures import Harness

Events = Sequence[NdrEventPayload]
FAST = PollerConfig(check_every_s=0.05, sweep_every_s=600, min_gap_s=0.01, retry_after_s=0.01)


@pytest.fixture
def sessions(session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    """Like the app's own factory, but on the test's connection, so everything rolls back."""
    return async_sessionmaker(
        session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


@pytest.fixture
def own_database(empty_url: str) -> str:
    command.upgrade(alembic_config(empty_url), "head")
    return empty_url


@pytest.fixture
async def real_sessions(own_database: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Separate connections, for tests where several things happen at once."""
    engine = create_async_engine(own_database)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


class World:
    def __init__(
        self,
        redis: Redis,
        sessions: async_sessionmaker[AsyncSession],
        cipher: PiiCipher,
        tms: Harness,
        config: PollerConfig = FAST,
    ) -> None:
        self.tms = tms
        self.redis = redis
        self.sessions = sessions
        self.cipher = cipher
        self.config = config
        self.ref = uuid.uuid4().hex
        self.wake = WakeSignal(redis, self.ref)

    def poller(self) -> NdrPoller:
        """A new one each time, as after a restart."""
        feed = NdrFeed(self.tms.client, self.redis, self.ref)
        return NdrPoller(feed, self.wake, self.sessions, self.cipher, "key", self.config)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        task = asyncio.create_task(self.poller().run())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def awbs(self) -> list[str]:
        async with self.sessions() as session:
            query = select(Shipment.awb).join(Conversation, Conversation.shipment_id == Shipment.id)
            return list(await session.scalars(query))

    async def until_stored(self, count: int) -> None:
        async with asyncio.timeout(20):
            while len(self.tms.records) == 0 or len(await self.awbs()) < count:  # noqa: ASYNC110
                await asyncio.sleep(0.02)


async def sweep(poller: NdrPoller) -> None:
    while not await poller.sweep_page():
        pass


def add_ndr(fake: FakeTms, **overrides: Any) -> str:
    event = ndr_event(len(fake.ndrs) + 1, **overrides).model_dump(mode="json")
    fake.ndrs.append(event)
    fake._add_shipment(event)
    return str(event["awb"])


async def test_every_ndr_becomes_one_conversation(
    redis: Redis, sessions: async_sessionmaker[AsyncSession], cipher: PiiCipher
) -> None:
    world = World(redis, sessions, cipher, Harness(redis, FakeTms(230)))
    await sweep(world.poller())
    await sweep(world.poller())
    assert sorted(await world.awbs()) == sorted(f"AWB{n}" for n in range(1, 231))
    async with sessions() as session:
        rows = await session.execute(
            select(TimelineEvent.type, func.count()).group_by(TimelineEvent.type)
        )
        assert {kind: number for kind, number in rows} == {
            TimelineEventType.NDR_RECEIVED: 230,
            TimelineEventType.CONVERSATION_CREATED: 230,
        }


async def test_ndrs_closing_during_a_sweep_hide_nothing(redis: Redis) -> None:
    fake = FakeTms(230)
    feed = NdrFeed(Harness(redis, fake).client, redis, uuid.uuid4().hex)
    seen: set[str] = set()

    async def handle(events: Events) -> None:
        seen.update(event.awb for event in events)
        # Close three that were already seen and three early ones, so later NDRs move up.
        still_open = [n for n in fake.ndrs if fake.shipments[n["awb"]]["status"] == "NDR"]
        for ndr in still_open[:3] + still_open[-3:]:
            seen.add(ndr["awb"])
            fake.shipments[ndr["awb"]]["status"] = "REATTEMPT_SCHEDULED"

    while not await feed.sweep_page(handle, repeat_after_s=60):
        pass
    assert seen == {f"AWB{n}" for n in range(1, 231)}
    assert await feed.sweep_due() is False


async def test_sweep_resumes_on_the_page_that_crashed(redis: Redis) -> None:
    tms = Harness(redis, FakeTms(230), script(Fault.NONE, Fault.NONE, Fault.ERROR_BEFORE))
    ref = uuid.uuid4().hex
    pages: list[list[str]] = []

    async def crash_on_third_page(events: Events) -> None:
        if len(pages) == 2:
            raise RuntimeError("crash")
        pages.append([event.awb for event in events])

    async def store(events: Events) -> None:
        pages.append([event.awb for event in events])

    with pytest.raises(RuntimeError, match="crash"):
        while True:
            await NdrFeed(tms.client, redis, ref).sweep_page(crash_on_third_page, 60)
    restarted = NdrFeed(tms.client, redis, ref)
    assert await restarted.sweep_due()
    while not await restarted.sweep_page(store, 60):
        pass
    assert [page[0] for page in pages] == ["AWB201", "AWB151", "AWB101", "AWB51", "AWB1"]


async def test_check_costs_one_call_when_nothing_is_new(
    redis: Redis, sessions: async_sessionmaker[AsyncSession], cipher: PiiCipher
) -> None:
    fake = FakeTms(230)
    world = World(redis, sessions, cipher, Harness(redis, fake))
    poller = world.poller()
    await sweep(poller)

    async def calls_for_check() -> tuple[int, int]:
        before = len(world.tms.transport.requests)
        new = await poller.check()
        return new, len(world.tms.transport.requests) - before

    await poller.check()  # learns where the list ends
    assert await calls_for_check() == (0, 1)
    add_ndr(fake)
    assert await calls_for_check() == (1, 2)  # and one more, to be sure there are no others
    for _ in range(130):
        add_ndr(fake)
    new, _ = await calls_for_check()
    assert new == 130
    assert len(await world.awbs()) == 361


async def test_check_finds_new_ndrs_after_the_list_got_shorter(
    redis: Redis, sessions: async_sessionmaker[AsyncSession], cipher: PiiCipher
) -> None:
    fake = FakeTms(230)
    world = World(redis, sessions, cipher, Harness(redis, fake))
    poller = world.poller()
    await sweep(poller)
    for n in range(1, 101):
        fake.shipments[f"AWB{n}"]["status"] = "RTO_CONFIRMED"
    added = add_ndr(fake)
    assert await poller.check() == 1
    assert added in await world.awbs()


async def test_failed_check_loses_nothing(
    redis: Redis,
    sessions: async_sessionmaker[AsyncSession],
    cipher: PiiCipher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeTms(60)
    world = World(redis, sessions, cipher, Harness(redis, fake))
    await sweep(world.poller())
    for _ in range(120):
        add_ndr(fake)
    poller = world.poller()

    async def crash(events: Events) -> int:
        raise RuntimeError("crash")

    monkeypatch.setattr(poller, "_store", crash)
    with pytest.raises(RuntimeError, match="crash"):
        await poller.check()
    assert await world.poller().check() == 120


async def test_running_poller_survives_outages_and_picks_up_new_ndrs(
    redis: Redis, real_sessions: async_sessionmaker[AsyncSession], cipher: PiiCipher
) -> None:
    fake = FakeTms(120)
    outage = script(*[Fault.NO_CONNECTION] * 12, Fault.RATE_LIMITED, Fault.ERROR_AFTER)
    world = World(redis, real_sessions, cipher, Harness(redis, fake, outage))
    async with world.running():
        await world.until_stored(120)
        add_ndr(fake)
        await world.until_stored(121)
    assert len(await world.awbs()) == 121


async def test_webhook_wakes_the_poller(
    redis: Redis,
    real_sessions: async_sessionmaker[AsyncSession],
    cipher: PiiCipher,
    settings: Settings,
    client_for: ClientFactory,
) -> None:
    token = uuid.uuid4().hex
    settings.tms_api_key = SecretStr(uuid.uuid4().hex)
    settings.tms_webhook_token = SecretStr(token)
    slow = PollerConfig(check_every_s=600, sweep_every_s=600, min_gap_s=0.01)
    world = World(redis, real_sessions, cipher, Harness(redis, FakeTms(3)), slow)
    world.ref = cipher.api_key_hash(settings.tms_api_key.get_secret_value())
    world.wake = WakeSignal(redis, world.ref)
    async with client_for(create_app(settings)) as web, world.running():
        await world.until_stored(3)
        await asyncio.sleep(0.2)
        add_ndr(world.tms.fake)
        await asyncio.sleep(0.2)
        assert len(await world.awbs()) == 3
        assert (await web.post("/api/webhooks/tms/wrong")).status_code == 404
        for _ in range(3):
            answer = await web.post(f"/api/webhooks/tms/{token}", content=b"not json \xff")
            assert answer.status_code == 202
        await world.until_stored(4)
    await redis.delete(*[key async for key in redis.scan_iter(f"tms:{{{world.ref}}}:*")])


async def test_webhook_is_off_without_a_token(
    settings: Settings, client_for: ClientFactory
) -> None:
    settings.tms_api_key = SecretStr("key")
    async with client_for(create_app(settings)) as web:
        assert (await web.post("/api/webhooks/tms/anything")).status_code == 404


async def test_wake_signals_do_not_pile_up(redis: Redis) -> None:
    wake = WakeSignal(redis, uuid.uuid4().hex)
    for _ in range(5):
        await wake.send()
    assert await wake.wait(0.2) is True
    assert await wake.wait(0.2) is False


async def test_urgent_conversations_come_first_and_ties_stay_in_order(
    session: AsyncSession, cipher: PiiCipher, account: int
) -> None:
    ndrs = NdrRepository(session, cipher)
    await ndrs.ingest(account, [ndr_event(n) for n in (1, 2, 3)])
    await ndrs.ingest(account, [ndr_event(4, attempt_no=2), ndr_event(5, cod_amount=1600)])
    repository = ConversationRepository(session)

    async def order() -> list[str]:
        found = await repository.to_contact(account, 10)
        awbs = {row.id: row.awb for row in await session.execute(select(Shipment.id, Shipment.awb))}
        return [awbs[conversation.shipment_id] for conversation in found]

    first = await order()
    assert first == ["AWB4", "AWB5", "AWB1", "AWB2", "AWB3"]
    assert await order() == first
    assert await repository.to_contact(account + 1, 10) == []


async def test_unusable_phone_number_skips_one_ndr_not_the_page(
    redis: Redis, sessions: async_sessionmaker[AsyncSession], cipher: PiiCipher
) -> None:
    fake = FakeTms(3)
    fake.ndrs[1]["customer"]["phone"] = "12345"
    world = World(redis, sessions, cipher, Harness(redis, fake))
    await sweep(world.poller())
    assert sorted(await world.awbs()) == ["AWB1", "AWB3"]


async def test_two_pollers_at_once_create_no_duplicates(
    redis: Redis, real_sessions: async_sessionmaker[AsyncSession], cipher: PiiCipher
) -> None:
    """Happens for a moment on every deploy. Uses real, separate connections."""
    fake = FakeTms(230)
    worlds = [World(redis, real_sessions, cipher, Harness(redis, fake)) for _ in range(3)]
    await asyncio.gather(*(sweep(world.poller()) for world in worlds))
    for _ in range(60):
        add_ndr(fake)
    await asyncio.gather(*(world.poller().check() for world in worlds))
    awbs = await worlds[0].awbs()
    assert len(awbs) == len(set(awbs)) == 290
