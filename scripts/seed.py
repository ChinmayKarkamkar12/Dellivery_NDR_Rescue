"""Load the pilot NDR events from data/ into the database. Safe to repeat.

Run: uv run --env-file .env python scripts/seed.py
"""

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.core.security import PiiCipher  # noqa: E402
from app.core.settings import Environment, get_settings  # noqa: E402
from app.db.repositories import NdrRepository, TmsAccountRepository  # noqa: E402
from app.tms.models import NdrEventPayload  # noqa: E402


async def main() -> None:
    settings = get_settings()
    if settings.env is Environment.PRODUCTION:
        sys.exit("Refusing to seed a production database.")
    lines = (ROOT / "data" / "ndr_events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [NdrEventPayload.model_validate_json(line) for line in lines if line.strip()]

    cipher = PiiCipher.from_settings(settings)
    engine = create_engine(settings)
    started = time.perf_counter()
    try:
        async with create_session_factory(engine).begin() as session:
            account = await TmsAccountRepository(session, cipher).get_or_create(
                "local-seed", label="Local seed data"
            )
            new = await NdrRepository(session, cipher).ingest(account, events)
    finally:
        await engine.dispose()
    print(f"{new} new of {len(events)} events in {time.perf_counter() - started:.2f}s")


if __name__ == "__main__":
    asyncio.run(main())
