"""Check our TMS client against the real sandbox, and print what the API really returns.

Creates a sandbox key if .env has none, and saves it there without printing it.

Run: uv run --env-file .env python scripts/verify_tms.py [--writes 50]
"""

import argparse
import asyncio
import sys
import time
import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.redis import create_redis  # noqa: E402
from app.core.security import PiiCipher  # noqa: E402
from app.core.settings import Environment, Settings, get_settings  # noqa: E402
from app.db.enums import Language, ReasonCode  # noqa: E402
from app.tms.breaker import CircuitBreaker  # noqa: E402
from app.tms.client import CallRecord, TmsClient, create_http_client  # noqa: E402
from app.tms.commands import Reattempt, Slot, idempotency_key  # noqa: E402
from app.tms.dates import allowed_reattempt_dates  # noqa: E402
from app.tms.errors import TmsUnavailable, TmsWriteUnconfirmed  # noqa: E402
from app.tms.limiter import RateLimiter  # noqa: E402
from app.tms.models import NdrEventPayload  # noqa: E402
from app.tms.sync import NdrFeed  # noqa: E402


class LoseFirstResponse(httpx.AsyncBaseTransport):
    """Lets the first try of every re-attempt reach the TMS, then throws the answer away."""

    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()
        self._seen: set[str] = set()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self._inner.handle_async_request(request)
        key = request.headers.get("Idempotency-Key")
        if request.url.path.endswith("/reattempt") and key and key not in self._seen:
            self._seen.add(key)
            await response.aclose()
            raise httpx.ReadTimeout("response thrown away on purpose", request=request)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


def shape(value: Any) -> Any:
    """Field names and types only, so no customer data is printed."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [shape(value[0]), f"x{len(value)}"] if value else []
    return type(value).__name__


async def get_key(settings: Settings) -> str:
    if settings.tms_api_key is not None:
        return settings.tms_api_key.get_secret_value()
    async with create_http_client(settings.tms_base_url) as http:
        for _ in range(5):
            try:
                response = await http.post("/v1/sandbox/tenants", json={"name": "ndr-sandbox"})
            except httpx.TransportError as error:
                sys.exit(f"Can't reach {settings.tms_base_url}: {error}")
            if response.status_code < 500:
                break
            await asyncio.sleep(1)
    response.raise_for_status()
    body = response.json()
    print("Tenant response:", shape(body))
    names = [name for name in ("api_key", "key", "token") if isinstance(body.get(name), str)]
    if not names:
        sys.exit("Can't find the key in the tenant response. Check the shape above.")
    key: str = body[names[0]]
    env = ROOT / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    lines = [line for line in lines if not line.startswith("TMS_API_KEY=")]
    env.write_text("\n".join([*lines, f"TMS_API_KEY={key}"]) + "\n", encoding="utf-8")
    print("Saved a new sandbox key to .env")
    return key


async def verify(writes: int) -> bool:
    settings = get_settings()
    if settings.env is not Environment.LOCAL:
        sys.exit("This writes test data. Run it locally, against the sandbox only.")
    api_key = await get_key(settings)
    ref = PiiCipher.from_settings(settings).api_key_hash(api_key)
    redis = create_redis(settings)
    records: list[CallRecord] = []

    async def observe(record: CallRecord) -> None:
        records.append(record)

    failures = []
    async with create_http_client(settings.tms_base_url, LoseFirstResponse()) as http:
        client = TmsClient(
            http, api_key, RateLimiter(redis, ref), CircuitBreaker(), observer=observe
        )
        started = time.monotonic()
        awbs: list[str] = []

        async def collect(events: Sequence[NdrEventPayload]) -> None:
            awbs.extend(event.awb for event in events)

        # Its own name, so this doesn't disturb the worker's sweep.
        feed = NdrFeed(client, redis, f"{ref}:verify")
        await feed.restart_sweep()
        while not await feed.sweep_page(collect, repeat_after_s=1):
            pass
        total = len(awbs)
        print(f"Sync: {total} NDRs, {len(set(awbs))} different, {time.monotonic() - started:.0f}s")
        if total != len(set(awbs)):
            failures.append("sync returned repeats")

        created = await client.create_sandbox_ndr(
            ReasonCode.CUSTOMER_NOT_REACHABLE, Language.EN, "Test Customer"
        )
        print("Created NDR:", shape(created))
        print("Shipment:", shape(await client.shipment(awbs[0])))
        print("Serviceable 411021:", await client.is_serviceable("411021"))

        day = allowed_reattempt_dates(datetime.now(UTC))[-1]
        results: Counter[str] = Counter()
        for awb in awbs[:writes]:
            command = Reattempt(date=day, slot=Slot.EVENING, note=f"check {uuid.uuid4().hex[:8]}")
            key = idempotency_key(0, awb, 1, command)  # one account in this script
            maybe_sent = False
            for _ in range(20):
                try:
                    result = await client.write(
                        awb, command, key, maybe_sent=maybe_sent, deadline_s=90
                    )
                    results[result.value] += 1
                    break
                except TmsWriteUnconfirmed:
                    maybe_sent = True
                except TmsUnavailable:
                    continue
            else:
                failures.append("a write never finished")
            shipment = await client.shipment(awb, deadline_s=90)
            bookings = [e for e in shipment["timeline"] if e["event"] == "REATTEMPT_SCHEDULED"]
            results[f"booked {len(bookings)}x"] += 1
            if len(bookings) != 1:
                failures.append(f"{awb} was booked {len(bookings)} times")
        print("Writes:", dict(results))

    await redis.aclose()
    outcomes = Counter(record.outcome.value for record in records)
    times = sorted(record.duration_ms for record in records if record.duration_ms)
    print("Calls:", dict(outcomes))
    print(f"p95 call time: {times[int(len(times) * 0.95) - 1]} ms")
    if outcomes["rate_limited"]:
        failures.append("the TMS sent a 429, so we went over its limit")
    print("FAILED: " + "; ".join(failures) if failures else "No failures found")
    return not failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--writes", type=int, default=50)
    sys.exit(0 if asyncio.run(verify(parser.parse_args().writes)) else 1)
