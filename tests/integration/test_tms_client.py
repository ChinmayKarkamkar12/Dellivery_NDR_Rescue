import asyncio
import time
import uuid
from datetime import date, datetime

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.security import PiiCipher
from app.db.enums import Language, ReasonCode
from app.db.repositories import (
    NdrRepository,
    ShipmentRepository,
    TimelineRepository,
    TmsAccountRepository,
)
from app.tms.breaker import CircuitBreaker
from app.tms.client import CallOutcome, WriteResult, _retry_after
from app.tms.commands import (
    Command,
    OptOutCustomer,
    Reattempt,
    ReturnToOrigin,
    Slot,
    SwitchToPrepaid,
    UpdateAddress,
)
from app.tms.errors import (
    InvalidReattemptDate,
    TmsProtocolError,
    TmsRejected,
    TmsUnavailable,
    TmsWriteUnconfirmed,
)
from app.tms.limiter import LimiterConfig, Priority, RateLimiter
from app.tms.recorder import TimelineRecorder
from tests.factories import ndr_event
from tests.fake_tms import FakeTms, Fault, script
from tests.tms_fixtures import BOOKING, NOW, Harness

# Reads and retries


async def test_reads_retry_server_errors_timeouts_and_429(redis: Redis) -> None:
    faults = script(Fault.ERROR_BEFORE, Fault.TIMEOUT_BEFORE, Fault.NO_CONNECTION)
    tms = Harness(redis, choose=faults)
    assert (await tms.client.shipment("AWB1"))["awb"] == "AWB1"
    assert [record.outcome for record in tms.records] == [
        CallOutcome.SERVER_ERROR,
        CallOutcome.TIMEOUT,
        CallOutcome.CONNECTION_ERROR,
        CallOutcome.OK,
    ]
    assert [record.attempt for record in tms.records] == [1, 2, 3, 4]


async def test_retries_stop_at_five(redis: Redis) -> None:
    tms = Harness(redis, choose=lambda _: Fault.ERROR_BEFORE)
    with pytest.raises(TmsUnavailable):
        await tms.client.shipment("AWB1")
    assert len(tms.transport.requests) == 5


async def test_client_errors_are_not_retried(redis: Redis) -> None:
    tms = Harness(redis)
    with pytest.raises(TmsRejected) as error:
        await tms.client.shipment("NOPE")
    assert (error.value.status, error.value.code) == (404, "NOT_FOUND")
    assert len(tms.transport.requests) == 1


async def test_awb_cannot_change_the_endpoint(redis: Redis) -> None:
    tms = Harness(redis)
    with pytest.raises(TmsRejected):
        await tms.client.shipment("../ndr?x=1")
    with pytest.raises(ValueError, match="path segment"):
        await tms.client.shipment("..")
    assert "/v1/ndr" not in {path for _, path, _ in tms.transport.requests}


async def test_retry_after_pauses_every_caller_of_the_key(redis: Redis) -> None:
    ref = uuid.uuid4().hex
    limiter = RateLimiter(redis, ref)
    started = time.monotonic()
    await limiter.pause(0.3)
    other = Harness(redis, limiter=RateLimiter(redis, ref))
    await other.client.shipment("AWB1")
    assert time.monotonic() - started >= 0.25


@pytest.mark.parametrize(
    ("header", "seconds"),
    [("7", 7), ("Mon, 21 Dec 2026 06:00:30 GMT", 30), ("soon", 5), (None, 5), ("-3", 0)],
)
def test_retry_after_formats(header: str | None, seconds: float) -> None:
    headers = {} if header is None else {"Retry-After": header}
    assert _retry_after(httpx.Response(429, headers=headers), NOW) == seconds


async def test_deadline_is_respected(redis: Redis) -> None:
    limiter = RateLimiter(redis, uuid.uuid4().hex)
    await limiter.pause(30)
    tms = Harness(redis, limiter=limiter)
    started = time.monotonic()
    with pytest.raises(TmsUnavailable):
        await tms.client.shipment("AWB1", deadline_s=0.5)
    assert time.monotonic() - started < 1
    assert tms.transport.requests == []


async def test_open_breaker_makes_no_calls(redis: Redis) -> None:
    breaker = CircuitBreaker(threshold=1, cooldown_s=60)
    breaker.record_failure()
    tms = Harness(redis, breaker=breaker)
    with pytest.raises(TmsUnavailable):
        await tms.client.shipment("AWB1")
    assert tms.transport.requests == []


async def test_pincode_and_sandbox_ndr(redis: Redis) -> None:
    tms = Harness(redis, choose=script(Fault.ERROR_BEFORE))
    assert await tms.client.is_serviceable("411021") is True
    assert await tms.client.is_serviceable("999999") is False
    created = await tms.client.create_sandbox_ndr(ReasonCode.COD_NOT_READY, Language.TA, "Test")
    [found] = await tms.client.ndrs_for(created["awb"])
    assert found.reason_code is ReasonCode.COD_NOT_READY


# Rate limit


async def test_never_over_the_limit_in_any_window(redis: Redis) -> None:
    config = LimiterConfig(limit=28, live_reserve=0, write_reserve=0, window_ms=1000)
    ref = uuid.uuid4().hex
    taken: list[float] = []

    async def worker() -> None:
        limiter = RateLimiter(redis, ref, config)
        for _ in range(12):
            while wait := await limiter.try_acquire(Priority.LIVE):  # noqa: ASYNC110
                await asyncio.sleep(wait)
            seconds, micros = await redis.time()
            taken.append(seconds + micros / 1e6)

    await asyncio.gather(*(worker() for _ in range(10)))
    assert len(taken) == 120
    taken.sort()
    # Slot 29 after any slot must come a full window later. 50 ms covers measuring delay.
    gaps = [later - earlier for earlier, later in zip(taken, taken[28:], strict=False)]
    assert min(gaps) >= 0.95


async def test_live_calls_keep_reserved_slots(redis: Redis) -> None:
    limiter = RateLimiter(
        redis, uuid.uuid4().hex, LimiterConfig(limit=5, live_reserve=2, write_reserve=0)
    )
    background = [await limiter.try_acquire(Priority.BACKGROUND) for _ in range(4)]
    assert background[:3] == [0, 0, 0]
    assert 0 < background[3] <= 61.001  # the window, plus 1 ms so the slot is surely free
    live = [await limiter.try_acquire(Priority.LIVE) for _ in range(3)]
    assert live[:2] == [0, 0]
    assert live[2] > 0


# Pagination


@pytest.mark.parametrize(
    "body",
    [
        {"data": [], "per_page": 50},
        {"data": [], "per_page": 50, "total": "1"},
        {"data": [], "per_page": 20, "total": 100},
        {"data": [], "more": [], "per_page": 50, "total": 0},
        {"per_page": 50, "total": 0},
    ],
)
async def test_unexpected_page_shape_is_an_error_not_an_empty_list(
    redis: Redis, body: dict[str, object]
) -> None:
    tms = Harness(redis)
    tms.http._transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    with pytest.raises(TmsProtocolError):
        await tms.client.ndr_page(1)


async def test_one_bad_record_does_not_block_the_page_or_leak(
    redis: Redis, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeTms(3)
    fake.ndrs[1]["address"]["pincode"] = "SECRET-PIN"
    page = await Harness(redis, fake).client.ndr_page(1)
    assert [event.awb for event in page.events] == ["AWB1", "AWB3"]
    output = capsys.readouterr()
    assert "SECRET-PIN" not in output.out + output.err


# Writes


@pytest.mark.parametrize("dedupe", [True, False])
@pytest.mark.parametrize("fault", [Fault.LOST_RESPONSE, Fault.ERROR_AFTER])
async def test_lost_response_is_read_back_not_resent(
    redis: Redis, fault: Fault, dedupe: bool
) -> None:
    tms = Harness(redis, FakeTms(dedupe=dedupe, now=lambda: NOW), script(fault))
    assert await tms.client.write("AWB1", BOOKING, "k") is WriteResult.RECONCILED
    assert tms.methods == ["POST", "GET"]
    assert tms.fake.writes == [("AWB1", "reattempt")]
    assert tms.records[-1].outcome is CallOutcome.RECONCILED


async def test_write_that_never_arrived_is_resent_with_the_same_key(redis: Redis) -> None:
    tms = Harness(redis, choose=script(Fault.TIMEOUT_BEFORE))
    assert await tms.client.write("AWB1", BOOKING, "k") is WriteResult.APPLIED
    assert tms.methods == ["POST", "GET", "POST"]
    assert tms.fake.seen_keys["AWB1"] == {"k"}
    assert tms.fake.writes == [("AWB1", "reattempt")]


@pytest.mark.parametrize("fault", [Fault.RATE_LIMITED, Fault.NO_CONNECTION])
async def test_no_read_back_when_the_write_clearly_did_not_happen(
    redis: Redis, fault: Fault
) -> None:
    tms = Harness(redis, choose=script(fault))
    assert await tms.client.write("AWB1", BOOKING, "k") is WriteResult.APPLIED
    assert tms.methods == ["POST", "POST"]


async def test_nothing_is_resent_until_the_read_back_works(redis: Redis) -> None:
    fake = FakeTms(dedupe=False, now=lambda: NOW)
    tms = Harness(redis, fake, script(Fault.LOST_RESPONSE, *[Fault.ERROR_BEFORE] * 4))
    with pytest.raises(TmsWriteUnconfirmed):
        await tms.client.write("AWB1", BOOKING, "k")
    assert tms.methods == ["POST", "GET", "GET", "GET", "GET"]
    result = await tms.client.write("AWB1", BOOKING, "k", maybe_sent=True)
    assert result is WriteResult.RECONCILED
    assert fake.writes == [("AWB1", "reattempt")]


async def test_total_outage_reports_whether_the_write_is_in_doubt(redis: Redis) -> None:
    tms = Harness(redis, choose=lambda _: Fault.NO_CONNECTION)
    with pytest.raises(TmsUnavailable) as error:
        await tms.client.write("AWB1", BOOKING, "k")
    assert not isinstance(error.value, TmsWriteUnconfirmed)


async def test_unreadable_shipment_relies_on_the_key(redis: Redis) -> None:
    tms = Harness(redis, choose=script(Fault.LOST_RESPONSE))
    tms.fake.hidden_fields = {"next_attempt"}
    assert await tms.client.write("AWB1", BOOKING, "k") is WriteResult.APPLIED
    assert tms.methods == ["POST", "GET", "POST"]
    assert tms.fake.writes == [("AWB1", "reattempt")]


async def test_refusal_caused_by_our_own_slow_write_counts_as_success(redis: Redis) -> None:
    fake = FakeTms(now=lambda: NOW)
    faults = script(Fault.TIMEOUT_BEFORE, Fault.NONE, Fault.REFUSED)

    def choose(request: httpx.Request) -> Fault:
        fault = faults(request)
        if fault is Fault.REFUSED:  # the first POST lands late, so the TMS refuses the second
            fake.shipments["AWB1"]["next_attempt"] = BOOKING.body()
        return fault

    tms = Harness(redis, fake, choose)
    assert await tms.client.write("AWB1", BOOKING, "k") is WriteResult.RECONCILED
    assert tms.methods == ["POST", "GET", "POST", "GET"]


@pytest.mark.parametrize("day", [date(2026, 12, 20), date(2026, 12, 25), date(2026, 12, 27)])
async def test_invalid_date_is_refused_without_a_call(redis: Redis, day: date) -> None:
    tms = Harness(redis)
    with pytest.raises(InvalidReattemptDate):
        await tms.client.write("AWB1", Reattempt(date=day, slot=Slot.MORNING), "k")
    assert tms.transport.requests == []


async def test_expired_date_still_finds_an_earlier_successful_write(redis: Redis) -> None:
    fake = FakeTms(now=lambda: NOW)
    await Harness(redis, fake).client.write("AWB1", BOOKING, "k")
    later = datetime.fromisoformat("2026-12-24T06:00:00+00:00")
    tms = Harness(redis, fake, now=later)
    assert await tms.client.write("AWB1", BOOKING, "k", maybe_sent=True) is WriteResult.RECONCILED
    with pytest.raises(InvalidReattemptDate):
        await tms.client.write("AWB2", BOOKING, "k2", maybe_sent=True)


async def test_rejection_is_final(redis: Redis) -> None:
    tms = Harness(redis)
    with pytest.raises(TmsRejected):
        await tms.client.write("NOPE", SwitchToPrepaid(), "k")
    assert tms.methods == ["POST"]


@pytest.mark.parametrize(
    "command",
    [
        BOOKING,
        UpdateAddress(line1="Flat 1", landmark="SBI ATM", city="Pune", pincode="411021"),
        SwitchToPrepaid(),
        ReturnToOrigin(reason="refused"),
        OptOutCustomer(),
    ],
    ids=lambda command: command.action.value,
)
async def test_every_kind_of_write_survives_a_lost_response(redis: Redis, command: Command) -> None:
    tms = Harness(redis, FakeTms(dedupe=False, now=lambda: NOW), script(Fault.LOST_RESPONSE))
    assert await tms.client.write("AWB1", command, "k") is WriteResult.RECONCILED
    assert len(tms.fake.writes) == 1


async def test_refusals_carry_the_tms_error_code(redis: Redis) -> None:
    tms = Harness(redis)
    far = UpdateAddress(line1="Flat 1", landmark="SBI ATM", city="Pune", pincode="999999")
    with pytest.raises(TmsRejected) as error:
        await tms.client.write("AWB1", far, "k1")
    assert error.value.code == "NOT_SERVICEABLE"
    await tms.client.write("AWB1", OptOutCustomer(), "k2")
    with pytest.raises(TmsRejected) as error:
        await tms.client.write("AWB1", BOOKING, "k3")
    assert error.value.code == "OPTED_OUT"


# Timeline


async def test_every_shipment_call_reaches_the_timeline(
    migrated_url: str, redis: Redis, cipher: PiiCipher
) -> None:
    # The recorder commits on its own, so this test uses its own account, not a rollback.
    engine = create_async_engine(migrated_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        account = await TmsAccountRepository(session, cipher).get_or_create(
            uuid.uuid4().hex, "Timeline"
        )
        await NdrRepository(session, cipher).ingest(account, [ndr_event()])

    tms = Harness(
        redis,
        choose=script(Fault.RATE_LIMITED, Fault.LOST_RESPONSE),
        observer=TimelineRecorder(sessions, account),
    )
    await tms.client.write("AWB1", BOOKING, "k")
    await tms.client.shipment("AWB2")  # not stored here: skipped, not an error

    async with sessions() as session:
        shipment = await ShipmentRepository(session).id_for(account, "AWB1")
        assert shipment is not None
        events = await TimelineRepository(session).for_shipment(shipment)
    await engine.dispose()
    calls = [(e.type.value, e.data["operation"], e.data["outcome"]) for e in events[2:]]
    assert calls == [
        ("tms_call", "reattempt", "rate_limited"),
        ("tms_retry", "reattempt", "timeout"),
        ("tms_retry", "read_back", "ok"),
        ("tms_reconciled", "reattempt", "reconciled"),
    ]


async def test_new_work_cannot_take_the_slots_kept_for_confirmed_writes(redis: Redis) -> None:
    config = LimiterConfig(limit=5, live_reserve=2, write_reserve=2)
    limiter = RateLimiter(redis, uuid.uuid4().hex, config)

    live = [await limiter.try_acquire(Priority.LIVE) for _ in range(4)]
    writes = [await limiter.try_acquire(Priority.WRITE) for _ in range(3)]

    assert live[:3] == [0, 0, 0] and live[3] > 0
    assert writes[:2] == [0, 0] and writes[2] > 0  # never past the limit itself


async def test_free_slots_are_counted_for_each_priority(redis: Redis) -> None:
    config = LimiterConfig(limit=5, live_reserve=2, write_reserve=1)
    limiter = RateLimiter(redis, uuid.uuid4().hex, config)
    await limiter.try_acquire(Priority.LIVE)

    assert [await limiter.free(p) for p in Priority] == [4, 3, 2]
    await limiter.pause(5)
    assert await limiter.free(Priority.WRITE) == 0
