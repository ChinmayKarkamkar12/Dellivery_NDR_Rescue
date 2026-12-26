"""Write-back under lost responses, against the real TMS sandbox.

    uv run --env-file .env python scripts/verify_writeback.py --conversations 30 --lose 0.5

Runs the app in this process with eval hooks on, and a transport that sends some TMS writes and
then throws their answers away (as a client-side timeout would), so the outbox must read back
before it may retry. Then reads every shipment's own TMS timeline, which records each change,
and checks there is exactly one change per conversation. Prints counts only, no customer data.
About 5 TMS calls per conversation, paced under the 30-a-minute limit; no LLM calls needed.
"""

import argparse
import asyncio
import random
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.core.settings import Environment, get_settings  # noqa: E402
from app.db.enums import OutboxStatus, TimelineEventType  # noqa: E402
from app.db.models import Conversation, OutboxEntry, TimelineEvent  # noqa: E402
from app.main import create_app  # noqa: E402

TMS_URL = "https://em6eedf3kv.ap-south-1.awsapprunner.com"
WRITES = ("/reattempt", "/address", "/payment-mode", "/rto")
# (reason, what the customer says first); every one is then confirmed with "yes".
CASES = [
    ("CUSTOMER_NOT_REACHABLE", "Yes please, deliver tomorrow evening"),
    ("FUTURE_DELIVERY_REQUESTED", "Day after tomorrow morning please"),
    ("ADDRESS_ISSUE", "Flat 12, Green Residency, Station Road, near City Hospital, pincode 400050"),
    ("COD_NOT_READY", "I'll pay online with UPI"),
    ("CUSTOMER_REFUSED", "I don't want it, please return it"),
]


class LosingTransport(httpx.AsyncBaseTransport):
    """Sends every request; for some writes, drops the answer after the TMS has applied it."""

    def __init__(self, lose: float, seed: int) -> None:
        self._inner = httpx.AsyncHTTPTransport()
        self._lose = lose
        self._rng = random.Random(seed)  # noqa: S311 - not secret
        self.calls: Counter[str] = Counter()  # per AWB
        self.lost = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")
        if len(parts) > 3 and parts[2] == "shipments":
            self.calls[parts[3]] += 1
        response = await self._inner.handle_async_request(request)
        is_write = request.method == "POST" and request.url.path.endswith(WRITES)
        if is_write and self._rng.random() < self._lose:
            await response.aread()
            self.lost += 1
            raise httpx.ReadTimeout("answer thrown away by the check", request=request)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


class Pacer:
    def __init__(self, gap_s: float) -> None:
        self._gap, self._last = gap_s, 0.0

    async def wait(self) -> None:
        delay = self._last + self._gap - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        self._last = time.monotonic()


async def tms_call(tms: httpx.AsyncClient, pacer: Pacer, method: str, path: str,
                   **kwargs: Any) -> dict[str, Any]:  # fmt: skip
    for _ in range(6):
        await pacer.wait()
        response = await tms.request(method, path, **kwargs)
        if response.status_code in (429, 500, 502, 503):
            await asyncio.sleep(float(response.headers.get("Retry-After", "3")))
            continue
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result
    raise RuntimeError(f"{method} {path} kept failing")


async def main(count: int, lose: float, gap_s: float, every_s: float) -> int:
    settings = get_settings()
    if settings.env is not Environment.LOCAL:
        sys.exit("Run this locally.")
    # No LLM: these messages are read by the rules, and the check is about the writes.
    settings = settings.model_copy(
        update={"eval_hooks_enabled": True, "gemini_api_keys": SecretStr(""),
                "openrouter_api_keys": SecretStr("")}
    )  # fmt: skip
    transport = LosingTransport(lose, seed=7)
    app = create_app(settings, tms_transport=transport)
    pacer = Pacer(gap_s)
    results: list[tuple[str, str, int, list[str]]] = []
    async with (
        httpx.AsyncClient(base_url=TMS_URL, timeout=20) as tms,
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app",
                          timeout=60) as hooks,
    ):  # fmt: skip
        key = (await tms_call(tms, pacer, "POST", "/v1/sandbox/tenants",
                              json={"name": "writeback"}))["api_key"]  # fmt: skip
        tms.headers["Authorization"] = f"Bearer {key}"
        plan = [CASES[i % len(CASES)] for i in range(count)]
        conversation_pacer = Pacer(every_s)
        for number, (reason, first) in enumerate(plan, 1):
            await conversation_pacer.wait()
            body = {"reason_code": reason, "language": "en", "customer_name": "Test Customer"}
            awb = (await tms_call(tms, pacer, "POST", "/v1/sandbox/ndr", json=body))["awb"]
            started = await hooks.post(
                "/api/eval/conversations", json={"awb": awb, "tms_api_key": key}
            )
            if started.status_code != 200:
                print(f"{number:3} {reason:26} start failed: {started.status_code}", flush=True)
                continue
            conversation_id = started.json()["conversation_id"]
            replies: list[str] = []
            for text in (first, "yes"):
                reply = await hooks.post(
                    f"/api/eval/conversations/{conversation_id}/messages", json={"text": text}
                )
                replies = [m["text"] for m in reply.json()["messages"]]
            results.append((awb, conversation_id, number, replies))
            print(f"{number:3} {reason:26} reply: {replies[-1][:40] if replies else '-'}",
                  flush=True)  # fmt: skip

        # Read every shipment's own timeline: one change each, never two.
        changes: Counter[int] = Counter()
        events: Counter[str] = Counter()
        bad: list[int] = []
        for awb, _, number, _ in results:
            shipment = await tms_call(tms, pacer, "GET", f"/v1/shipments/{awb}")
            made = [e["event"] for e in shipment.get("timeline", [])
                    if e["event"] != "DELIVERY_FAILED"]  # fmt: skip
            events.update(made)
            changes[len(made)] += 1
            if len(made) != 1:
                bad.append(number)

    # What the outbox and the timeline recorded.
    engine = create_async_engine(settings.database_url.get_secret_value())
    ids = [conversation_id for _, conversation_id, _, _ in results]
    async with async_sessionmaker(engine)() as session:
        rows = (await session.execute(select(OutboxEntry).where(
            OutboxEntry.conversation_id.in_(ids)))).scalars().all()  # fmt: skip
        shipments = select(Conversation.shipment_id).where(Conversation.id.in_(ids))
        reconciles = await session.scalar(
            select(func.count(TimelineEvent.id)).where(
                TimelineEvent.type == TimelineEventType.TMS_RECONCILED,
                TimelineEvent.shipment_id.in_(shipments),
            )
        )
    await engine.dispose()
    done = [r for r in rows if r.status is OutboxStatus.DONE]
    seconds = sorted((r.completed_at - r.created_at).total_seconds() for r in done
                     if r.completed_at)  # fmt: skip
    statuses = Counter(r.status.value for r in rows)
    writes_sent = len(rows)
    extra = sum(transport.calls.values()) - 2 * writes_sent  # a pre-read and one write each

    print(f"\nconversations {len(results)}, outbox rows {writes_sent}: {dict(statuses)}")
    print(f"answers thrown away: {transport.lost}; reconciled by read-back: {reconciles}")
    print(f"TMS changes per shipment: {dict(changes)}; events: {dict(events)}")
    print(f"write success {len(done)}/{writes_sent}; "
          f"extra shipment calls beyond pre-read + write: {extra} "
          f"({extra / max(writes_sent, 1):.2f} per write)")  # fmt: skip
    if len(seconds) >= 2:
        p95 = statistics.quantiles(seconds, n=20)[18]
        print(f"confirmation to TMS write: p50 {statistics.median(seconds):.2f} s, "
              f"p95 {p95:.2f} s, max {max(seconds):.2f} s")  # fmt: skip
    print("double or missing changes:", bad or "none")
    return 0 if not bad and len(done) == writes_sent else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--conversations", type=int, default=30)
    parser.add_argument("--lose", type=float, default=0.5, help="share of write answers lost")
    parser.add_argument("--gap", type=float, default=2.2, help="seconds between our own calls")
    parser.add_argument(
        "--every", type=float, default=12.0,
        help="seconds per conversation: about 5 TMS calls each, under 30 a minute with ours",
    )  # fmt: skip
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.conversations, args.lose, args.gap, args.every)))
