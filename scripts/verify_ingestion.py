"""Check a running worker against the real sandbox: is every NDR stored, and how fast?

Start the worker first, for example with `docker compose up -d --build --wait`.

Run: uv run --env-file .env python scripts/verify_ingestion.py [--minutes 15]
"""

import argparse
import asyncio
import random
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.core.redis import create_redis  # noqa: E402
from app.core.security import PiiCipher  # noqa: E402
from app.core.settings import Environment, get_settings  # noqa: E402
from app.db.enums import Language, ReasonCode  # noqa: E402
from app.db.models import Conversation, NdrEvent, Shipment  # noqa: E402
from app.db.repositories import NdrRepository, TmsAccountRepository  # noqa: E402
from app.tms.breaker import CircuitBreaker  # noqa: E402
from app.tms.client import CallRecord, TmsClient, create_http_client  # noqa: E402
from app.tms.limiter import RateLimiter  # noqa: E402
from app.tms.models import NdrEventPayload  # noqa: E402
from app.tms.sync import NdrFeed  # noqa: E402

GIVE_UP_AFTER_S = 180


async def verify(minutes: float) -> bool:
    settings = get_settings()
    if settings.env is not Environment.LOCAL or settings.tms_api_key is None:
        sys.exit("This creates test NDRs. Run it locally, with TMS_API_KEY in .env.")
    api_key = settings.tms_api_key.get_secret_value()
    cipher = PiiCipher.from_settings(settings)
    ref = cipher.api_key_hash(api_key)
    redis = create_redis(settings)
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    outcomes: Counter[str] = Counter()
    failures: list[str] = []
    waits: list[float] = []

    async def observe(record: CallRecord) -> None:
        outcomes[record.outcome.value] += 1

    async with sessions.begin() as session:
        account = await TmsAccountRepository(session, cipher).get_or_create(api_key, "Main")

    async def conversations_for(awb: str) -> int:
        async with sessions() as session:
            query = (
                select(func.count())
                .select_from(Conversation)
                .join(Shipment, Shipment.id == Conversation.shipment_id)
                .where(Shipment.tms_account_id == account, Shipment.awb == awb)
            )
            return await session.scalar(query) or 0

    async with create_http_client(settings.tms_base_url) as http:
        client = TmsClient(
            http, api_key, RateLimiter(redis, ref), CircuitBreaker(), observer=observe
        )
        end = time.monotonic() + minutes * 60
        while time.monotonic() < end:
            ndr = await client.create_sandbox_ndr(
                random.choice(list(ReasonCode)),  # noqa: S311 - not security
                Language.EN,
                "Test Customer",
            )
            created = time.monotonic()
            while not await conversations_for(ndr["awb"]):
                if time.monotonic() - created > GIVE_UP_AFTER_S:
                    failures.append(f"{ndr['awb']} was never picked up")
                    break
                await asyncio.sleep(0.25)
            else:
                waits.append(time.monotonic() - created)
            await asyncio.sleep(random.uniform(5, 40))  # noqa: S311 - not security

        # Compare the whole list with the database.
        listed: dict[tuple[str, int], NdrEventPayload] = {}

        async def collect(events: Sequence[NdrEventPayload]) -> None:
            listed.update({(event.awb, event.attempt_no): event for event in events})

        feed = NdrFeed(client, redis, f"{ref}:verify")
        await feed.restart_sweep()
        while not await feed.sweep_page(collect, repeat_after_s=1):
            pass
        total = (await client.ndr_page(1)).total

    async with sessions() as session:
        missing = await NdrRepository(session, cipher).unseen(account, list(listed.values()))
        events, conversations = (
            await session.execute(
                select(func.count(NdrEvent.id), func.count(func.distinct(Conversation.id)))
                .join(Shipment, Shipment.id == NdrEvent.shipment_id)
                .outerjoin(Conversation, Conversation.ndr_event_id == NdrEvent.id)
                .where(Shipment.tms_account_id == account)
            )
        ).one()
    await redis.aclose()
    await engine.dispose()

    print(f"TMS says {total} open NDRs, and we could read {len(listed)} of them")
    print(f"Stored: {events} NDRs, {conversations} conversations, {len(missing)} missing")
    if missing or total != len(listed):
        failures.append("the database doesn't match the TMS")
    if events != conversations:
        failures.append("not exactly one conversation per NDR")
    if waits:
        waits.sort()
        print(
            f"NDR to conversation, {len(waits)} tries: median {waits[len(waits) // 2]:.1f}s, "
            f"slowest {waits[-1]:.1f}s"
        )
    print("Calls by this script:", dict(outcomes))
    if outcomes["rate_limited"]:
        failures.append("the TMS sent a 429")
    print("FAILED: " + "; ".join(failures) if failures else "No failures found")
    return not failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=15)
    sys.exit(0 if asyncio.run(verify(parser.parse_args().minutes)) else 1)
