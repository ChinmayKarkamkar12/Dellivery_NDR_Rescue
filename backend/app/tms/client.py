"""Client for the TMS: rate limited, retried, and safe against double writes.

How a write avoids happening twice:

1. Every try carries the same Idempotency-Key, which the TMS dedupes on.
2. After any answer that leaves doubt (timeout, dropped connection, 5xx), the shipment is read
   back first. The write is sent again only if the shipment doesn't show it.
3. If doubt remains when time runs out, TmsWriteUnconfirmed tells the caller to come back with
   the same key and maybe_sent=True. The same applies if the caller is cancelled mid-write.
"""

import asyncio
import math
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.core.logging import get_logger
from app.db.enums import Language, ReasonCode
from app.tms.breaker import CircuitBreaker
from app.tms.commands import Command, Reattempt, ShipmentSnapshot
from app.tms.dates import check_reattempt_date
from app.tms.errors import (
    TmsBusy,
    TmsProtocolError,
    TmsRejected,
    TmsUnavailable,
    TmsWriteUnconfirmed,
)
from app.tms.limiter import Priority, RateLimiter
from app.tms.models import NdrEventPayload

logger = get_logger(__name__)

PAGE_SIZE = 50
# Longer than the rate limit window, because background work may have to wait for all of it.
BACKGROUND_DEADLINE_S = 150.0
_MAX_REQUEST_S = 10.0


class CallOutcome(StrEnum):
    OK = "ok"
    REJECTED = "rejected"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    CONNECTION_ERROR = "connection_error"
    CIRCUIT_OPEN = "circuit_open"
    NO_SLOT = "no_slot"
    RECONCILED = "reconciled"  # read back, and the write had been applied


@dataclass(frozen=True)
class CallRecord:
    operation: str
    awb: str | None
    attempt: int
    outcome: CallOutcome
    status: int | None = None
    duration_ms: int = 0


Observer = Callable[[CallRecord], Awaitable[None]]


class WriteResult(StrEnum):
    APPLIED = "applied"
    RECONCILED = "reconciled"


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    base_s: float = 0.5
    cap_s: float = 20.0

    def delay(self, attempt: int) -> float:
        """Exponential backoff with full jitter."""
        ceiling = min(self.cap_s, self.base_s * 2 ** (attempt - 1))
        return random.uniform(0, ceiling)  # noqa: S311 - not security


@dataclass(frozen=True)
class NdrPage:
    number: int
    last: int  # number of the last page, 1 if the list is empty
    total: int  # NDRs in the whole list
    events: list[NdrEventPayload]


class _Transient(Exception):
    """This try failed, but another might work."""

    def __init__(
        self,
        outcome: CallOutcome,
        *,
        may_have_applied: bool = False,
        retry_after: float | None = None,
        out_of_time: bool = False,
    ) -> None:
        super().__init__(outcome.value)
        self.outcome = outcome
        self.may_have_applied = may_have_applied
        self.retry_after = retry_after
        self.out_of_time = out_of_time


def create_http_client(
    base_url: str, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """One pool for all TMS keys. Redirects stay off, so a key can't follow one elsewhere."""
    return httpx.AsyncClient(
        base_url=base_url,
        transport=transport,
        timeout=httpx.Timeout(8.0, connect=3.0),
        limits=httpx.Limits(max_connections=20),
        follow_redirects=False,
    )


class TmsClient:
    """All calls for one TMS key."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str,
        limiter: RateLimiter,
        breaker: CircuitBreaker,
        *,
        observer: Observer | None = None,
        retry: RetryPolicy | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = http
        self._auth = {"Authorization": f"Bearer {api_key}"}
        self._limiter = limiter
        self._breaker = breaker
        self._observer = observer
        self._retry = retry or RetryPolicy()
        self._now = now

    # Reads

    async def ndr_page(
        self,
        page: int,
        status: str = "open",
        *,
        priority: Priority = Priority.BACKGROUND,
        deadline_s: float = BACKGROUND_DEADLINE_S,
    ) -> NdrPage:
        params = {"status": status, "page": page, "per_page": PAGE_SIZE}
        body = await self._get("/v1/ndr", "list_ndrs", None, priority, deadline_s, params)
        return _parse_ndr_page(body, page)

    async def ndrs_for(self, awb: str, *, deadline_s: float = 15) -> list[NdrEventPayload]:
        params = {"awb": awb}
        body = await self._get("/v1/ndr", "get_ndr", awb, Priority.LIVE, deadline_s, params)
        return _parse_events(body)

    async def shipment(
        self, awb: str, *, deadline_s: float = 15, priority: Priority = Priority.LIVE
    ) -> dict[str, Any]:
        path = f"/v1/shipments/{_segment(awb)}"
        return await self._get(path, "get_shipment", awb, priority, deadline_s)

    async def is_serviceable(self, pincode: str, *, deadline_s: float = 15) -> bool:
        path = f"/v1/pincodes/{_segment(pincode)}"
        try:
            body = await self._get(path, "get_pincode", None, Priority.LIVE, deadline_s)
        except TmsRejected as error:
            if error.status == httpx.codes.NOT_FOUND:
                return False
            raise
        serviceable = body.get("serviceable")
        if not isinstance(serviceable, bool):
            raise TmsProtocolError("No 'serviceable' flag in the pincode response")
        return serviceable

    # Writes

    async def has_room_to_write(self) -> bool:
        """True if there are slots for the read before a write and for the write itself."""
        try:
            return await self._limiter.free(Priority.WRITE) >= 2
        except RedisError as error:
            logger.error("tms_limiter_unavailable", error=type(error).__name__)
            return False

    async def write(
        self,
        awb: str,
        command: Command,
        idempotency_key: str,
        *,
        maybe_sent: bool = False,
        deadline_s: float = 20,
    ) -> WriteResult:
        """Apply `command` exactly once.

        Pass maybe_sent=True whenever an earlier call with this key didn't clearly finish:
        after TmsWriteUnconfirmed, a cancelled call, or a crash.

        Raises TmsRejected, InvalidReattemptDate or TmsUnavailable if it was not applied, and
        TmsWriteUnconfirmed if that isn't known.
        """
        deadline = self._deadline(deadline_s)
        # Once set, this stays set: a slow request can still land after a read-back missed it.
        in_doubt = maybe_sent
        busy = False
        for attempt in range(1, self._retry.max_attempts + 1):
            unclear = False
            try:
                if in_doubt:
                    applied = await self._read_back(awb, command, attempt, deadline)
                    if applied:
                        return WriteResult.RECONCILED
                    # Not there, or can't tell. Either way the key makes a resend safe.
                    unclear = applied is None
                self._check_still_valid(command, unclear)
                await self._attempt(
                    "POST",
                    f"/v1/shipments/{_segment(awb)}/{command.path}",
                    command.action.value,
                    awb,
                    attempt,
                    Priority.WRITE,
                    deadline,
                    json=command.body(),
                    headers={"Idempotency-Key": idempotency_key},
                )
                return WriteResult.APPLIED
            except _Transient as error:
                busy = error.outcome is CallOutcome.NO_SLOT
                in_doubt = in_doubt or error.may_have_applied
                if not await self._wait_to_retry(attempt, error, deadline):
                    break
            except TmsRejected as error:
                if not in_doubt:
                    raise
                # An earlier try may be the very reason for this "no".
                return await self._settle_rejection(awb, command, attempt, deadline, error)
        if in_doubt:
            raise TmsWriteUnconfirmed(f"{command.action.value} may or may not have been applied")
        refusal = TmsBusy if busy else TmsUnavailable
        raise refusal(f"{command.action.value} was not applied")

    async def create_sandbox_ndr(
        self, reason_code: ReasonCode, language: Language, customer_name: str
    ) -> dict[str, Any]:
        """Sandbox only: make a fresh NDR to test with."""
        body = {
            "reason_code": reason_code.value,
            "language": language.value,
            "customer_name": customer_name,
        }
        return await self._request(
            "POST",
            "/v1/sandbox/ndr",
            "create_sandbox_ndr",
            None,
            Priority.BACKGROUND,
            BACKGROUND_DEADLINE_S,
            json=body,
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )

    # Internals

    def _check_still_valid(self, command: Command, unclear: bool) -> None:
        if not isinstance(command, Reattempt):
            return
        try:
            check_reattempt_date(command.date, self._now())
        except ValueError:
            if unclear:
                raise TmsWriteUnconfirmed("date has passed, earlier try unclear") from None
            raise

    async def _read_back(
        self, awb: str, command: Command, attempt: int, deadline: float
    ) -> bool | None:
        path = f"/v1/shipments/{_segment(awb)}"
        try:
            response = await self._attempt(
                "GET", path, "read_back", awb, attempt, Priority.WRITE, deadline
            )
        except TmsRejected:
            raise TmsWriteUnconfirmed("read-back was refused") from None
        try:
            snapshot = ShipmentSnapshot.model_validate(_unwrap_shipment(_json(response)))
        except (ValidationError, TmsProtocolError):
            logger.error("tms_read_back_not_understood", action=command.action.value)
            return None
        applied = command.applied(snapshot)
        if applied is None:
            logger.error("tms_read_back_not_understood", action=command.action.value)
        if applied:
            await self._observe(
                CallRecord(command.action.value, awb, attempt, CallOutcome.RECONCILED)
            )
        return applied

    async def _settle_rejection(
        self, awb: str, command: Command, attempt: int, deadline: float, error: TmsRejected
    ) -> WriteResult:
        try:
            applied = await self._read_back(awb, command, attempt, deadline)
        except _Transient:
            applied = None
        if applied:
            return WriteResult.RECONCILED
        if applied is None:
            raise TmsWriteUnconfirmed("rejected after an unclear earlier try") from error
        raise error

    async def _get(
        self,
        path: str,
        operation: str,
        awb: str | None,
        priority: Priority,
        deadline_s: float,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._request("GET", path, operation, awb, priority, deadline_s, params=params)

    async def _request(
        self,
        method: str,
        path: str,
        operation: str,
        awb: str | None,
        priority: Priority,
        deadline_s: float,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """For calls that are safe to repeat as they are."""
        deadline = self._deadline(deadline_s)
        busy = False
        for attempt in range(1, self._retry.max_attempts + 1):
            try:
                return _json(
                    await self._attempt(
                        method, path, operation, awb, attempt, priority, deadline, **kwargs
                    )
                )
            except _Transient as error:
                busy = error.outcome is CallOutcome.NO_SLOT
                if not await self._wait_to_retry(attempt, error, deadline):
                    break
        raise (TmsBusy if busy else TmsUnavailable)(f"{operation} failed")

    async def _attempt(
        self,
        method: str,
        path: str,
        operation: str,
        awb: str | None,
        attempt: int,
        priority: Priority,
        deadline: float,
        *,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        """One try. Returns a 2xx response, or raises _Transient or TmsRejected."""

        async def report(
            outcome: CallOutcome, status: int | None = None, started: float = 0
        ) -> None:
            duration = round((time.perf_counter() - started) * 1000) if started else 0
            await self._observe(CallRecord(operation, awb, attempt, outcome, status, duration))

        if not self._breaker.allow():
            await report(CallOutcome.CIRCUIT_OPEN)
            raise _Transient(CallOutcome.CIRCUIT_OPEN)
        if not await self._wait_for_slot(priority, deadline):
            await report(CallOutcome.NO_SLOT)
            raise _Transient(CallOutcome.NO_SLOT, out_of_time=True)

        started = time.perf_counter()
        remaining = max(0.001, deadline - asyncio.get_running_loop().time())
        try:
            async with asyncio.timeout(min(_MAX_REQUEST_S, remaining)):
                response = await self._http.request(
                    method, path, headers={**self._auth, **(headers or {})}, **kwargs
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            self._breaker.record_failure()
            await report(CallOutcome.CONNECTION_ERROR, started=started)
            raise _Transient(CallOutcome.CONNECTION_ERROR) from None  # nothing was sent
        except (TimeoutError, httpx.TransportError) as error:
            self._breaker.record_failure()
            timed_out = isinstance(error, TimeoutError | httpx.TimeoutException)
            outcome = CallOutcome.TIMEOUT if timed_out else CallOutcome.CONNECTION_ERROR
            await report(outcome, started=started)
            raise _Transient(outcome, may_have_applied=True) from None

        status = response.status_code
        if status >= 500 or status == httpx.codes.REQUEST_TIMEOUT:
            self._breaker.record_failure()
            await report(CallOutcome.SERVER_ERROR, status, started)
            raise _Transient(CallOutcome.SERVER_ERROR, may_have_applied=True)
        self._breaker.record_success()
        if status == httpx.codes.TOO_MANY_REQUESTS:
            retry_after = _retry_after(response, self._now())
            await self._pause(retry_after)
            await report(CallOutcome.RATE_LIMITED, status, started)
            raise _Transient(CallOutcome.RATE_LIMITED, retry_after=retry_after)
        if not response.is_success:
            await report(CallOutcome.REJECTED, status, started)
            raise TmsRejected(operation, status, _error_code(response))
        await report(CallOutcome.OK, status, started)
        return response

    async def _wait_for_slot(self, priority: Priority, deadline: float) -> bool:
        """Never call without a slot, even if Redis is down: the limit matters more."""
        loop = asyncio.get_running_loop()
        while True:
            try:
                wait = await self._limiter.try_acquire(priority)
            except RedisError as error:
                logger.error("tms_limiter_unavailable", error=type(error).__name__)
                return False
            if wait == 0:
                return True
            if loop.time() + wait >= deadline:
                return False
            await asyncio.sleep(wait)

    async def _pause(self, seconds: float) -> None:
        try:
            await self._limiter.pause(seconds)
        except RedisError as error:
            logger.error("tms_limiter_unavailable", error=type(error).__name__)

    async def _wait_to_retry(self, attempt: int, error: _Transient, deadline: float) -> bool:
        if error.out_of_time or attempt >= self._retry.max_attempts:
            return False
        delay = self._retry.delay(attempt) + (error.retry_after or 0)
        if asyncio.get_running_loop().time() + delay >= deadline:
            return False
        await asyncio.sleep(delay)
        return True

    async def _observe(self, record: CallRecord) -> None:
        # No AWB or URL in the log. The timeline has them.
        logger.info(
            "tms_call",
            operation=record.operation,
            attempt=record.attempt,
            outcome=record.outcome.value,
            status=record.status,
            duration_ms=record.duration_ms,
        )
        if self._observer is not None:
            await self._observer(record)

    @staticmethod
    def _deadline(seconds: float) -> float:
        return asyncio.get_running_loop().time() + seconds


def _segment(value: str) -> str:
    """Escape a path segment, so a customer-supplied value can't change the endpoint."""
    if value in ("", ".", ".."):
        raise ValueError("Invalid path segment")
    return quote(value, safe="")


def _retry_after(response: httpx.Response, now: datetime) -> float:
    """Seconds to wait. The header may hold seconds or an HTTP date."""
    value = response.headers.get("Retry-After", "")
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, (parsedate_to_datetime(value) - now).total_seconds())
    except (ValueError, TypeError):
        return 5.0


def _error_code(response: httpx.Response) -> str | None:
    """The machine-readable code only. The message could repeat customer data."""
    try:
        code = response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None
    return code if isinstance(code, str) and re.fullmatch(r"[A-Z_]{1,40}", code) else None


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        raise TmsProtocolError("Response is not JSON") from None
    if not isinstance(body, dict):
        raise TmsProtocolError("Response is not a JSON object")
    return body


def _unwrap_shipment(body: dict[str, Any]) -> dict[str, Any]:
    inner = body.get("shipment")
    return inner if isinstance(inner, dict) else body


def _parse_events(body: dict[str, Any]) -> list[NdrEventPayload]:
    """The docs don't name the list field, so accept any name as long as there is only one."""
    lists = [value for value in body.values() if isinstance(value, list)]
    if len(lists) != 1:
        raise TmsProtocolError(f"Expected one list of NDRs, found {len(lists)}")
    events = []
    for index, item in enumerate(lists[0]):
        try:
            events.append(NdrEventPayload.model_validate(item))
        except ValidationError as error:
            # One bad record must not block the others. Log where, never what.
            fields = [".".join(map(str, problem["loc"])) for problem in error.errors()]
            logger.error("tms_ndr_invalid", index=index, fields=fields)
    return events


def _parse_ndr_page(body: dict[str, Any], page: int) -> NdrPage:
    total, per_page = body.get("total"), body.get("per_page")
    if not isinstance(total, int) or total < 0:
        raise TmsProtocolError("No usable total, so the end of the list can't be known")
    if per_page != PAGE_SIZE:
        raise TmsProtocolError("The TMS used a different page size than we asked for")
    return NdrPage(page, max(1, math.ceil(total / PAGE_SIZE)), total, _parse_events(body))
