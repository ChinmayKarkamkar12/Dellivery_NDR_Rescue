"""Many customers at once, through the eval hooks, against the fake TMS.

    uv run python scripts/load_test.py --users 50 --minutes 5
    uv run python scripts/load_test.py --users 50 --minutes 2 --one-key

Starts its own fake TMS (30 calls a minute per key, as the real one) and app, with no model,
so it measures the app, its database and the pacing of TMS calls. By default every
conversation has its own TMS key, to load the app; with --one-key they all share one, as one
brand's account would, which shows what that limit allows. Needs Postgres and Redis.
"""

import argparse
import asyncio
import itertools
import os
import random
import statistics
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from tests.fake_tms import FakeTms  # noqa: E402

TMS = "http://127.0.0.1:9100"
APP = "http://127.0.0.1:8100"
# The fake wants a key on every call, its statistics included.
STATS_AUTH = {"Authorization": "Bearer load-stats"}
SCRIPTS = {
    "COD_NOT_READY": ["I'll pay online", "yes"],
    "CUSTOMER_REFUSED": ["I don't want it, return it", "yes"],
    "CUSTOMER_NOT_REACHABLE": ["tomorrow evening", "yes"],
    "FUTURE_DELIVERY_REQUESTED": ["day after tomorrow morning", "yes"],
    "ADDRESS_ISSUE": ["Flat 3, Orchid Society, near police station, 411045", "yes"],
}


def serve_tms(shipments: int) -> None:
    """The fake TMS, plus /stats: the busiest minute any key had, and how often it said 429."""
    fake = FakeTms(shipments, rate_limit=30)
    served: dict[str, list[float]] = defaultdict(list)
    refused = Counter[str]()

    @fake.app.middleware("http")
    async def count(request: Any, call_next: Any) -> Any:
        response = await call_next(request)
        key = request.headers.get("Authorization", "")
        if request.url.path == "/stats":
            return response
        if response.status_code == 429:
            refused[key] += 1
        else:
            served[key].append(time.monotonic())
        return response

    @fake.app.get("/stats")
    async def stats() -> dict[str, int]:
        busiest = 0
        for times in served.values():
            first = 0
            for last, moment in enumerate(times):
                while moment - times[first] >= 60:
                    first += 1
                busiest = max(busiest, last - first + 1)
        return {
            "calls": sum(map(len, served.values())),
            "busiest_minute": busiest,
            "refused": sum(refused.values()),
            "writes": len(fake.writes),
            "doubled": len(fake.writes) - len(set(fake.writes)),
        }

    uvicorn.run(fake.app, host="127.0.0.1", port=9100, log_level="warning")


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))] if ordered else 0.0


async def drive(users: int, seconds: float, one_key: bool) -> None:
    async with httpx.AsyncClient(timeout=60) as http:
        listing = []
        for page in itertools.count(1):
            answer = await http.get(
                f"{TMS}/v1/ndr",
                params={"page": page, "per_page": 50},
                headers={"Authorization": f"Bearer loader-{uuid.uuid4().hex}-{page}"},
            )
            listing += answer.json()["data"]
            if answer.json()["next_page"] is None:
                break
        random.shuffle(listing)
        queue = iter(listing)
        shared = f"load-{uuid.uuid4().hex}"
        starts: list[float] = []
        turns: list[float] = []
        errors = Counter[str]()
        outcomes = Counter[str]()
        deadline = time.monotonic() + seconds

        async def post(path: str, body: dict[str, str], times: list[float]) -> Any:
            began = time.perf_counter()
            try:
                response = await http.post(APP + path, json=body)
            except httpx.HTTPError as error:
                errors[type(error).__name__] += 1
                return None
            times.append(time.perf_counter() - began)
            if response.status_code != 200:
                errors[f"HTTP {response.status_code}"] += 1
                return None
            return response.json()

        async def customer() -> None:
            while time.monotonic() < deadline:
                ndr = next(queue, None)
                if ndr is None:
                    errors["ran out of shipments"] += 1
                    return
                key = shared if one_key else f"load-{uuid.uuid4().hex}"
                body = {"awb": ndr["awb"], "tms_api_key": key}
                started = await post("/api/eval/conversations", body, starts)
                if started is None:
                    await asyncio.sleep(10)  # as a real caller would, not at once
                    continue
                path = f"/api/eval/conversations/{started['conversation_id']}/messages"
                said: Any = None
                for text in SCRIPTS[ndr["reason_code"]]:
                    await asyncio.sleep(random.uniform(1, 4))  # noqa: S311 - reading and typing
                    said = await post(path, {"text": text}, turns)
                    if said is None:
                        break
                if said is not None:
                    reply = " ".join(m["text"] for m in said["messages"])
                    finished = reply.startswith(("Booked", "Done.", "Updated."))
                    outcomes["told it is done" if finished else "told we are on it"] += 1

        await asyncio.gather(*(customer() for _ in range(users)))
        stats = (await http.get(f"{TMS}/stats", headers=STATS_AUTH)).json()

    keys = "one shared TMS key" if one_key else "a TMS key per conversation"
    print(f"{users} users for {seconds / 60:g} minutes, {keys}")
    print(f"conversations: {dict(outcomes)}; errors: {dict(errors) or 'none'}")
    for name, values in (("start", starts), ("turn", turns)):
        if values:
            print(
                f"{name}: {len(values)} requests, p50 {statistics.median(values):.2f} s, "
                f"p95 {percentile(values, 0.95):.2f} s, max {max(values):.2f} s"
            )
    print(f"TMS: {stats}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--minutes", type=float, default=5)
    parser.add_argument("--one-key", action="store_true")
    parser.add_argument("--serve-tms", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve_tms:
        serve_tms(args.serve_tms)
        return
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / "backend"), str(ROOT)]))
    log = (ROOT / "load_test.log").open("w", encoding="utf-8")
    shipments = int(args.users * args.minutes * 60 / 5) + args.users
    servers = [
        subprocess.Popen(  # noqa: S603 - this script and our own test stack
            [sys.executable, __file__, "--serve-tms", str(shipments)],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=log,
        ),
        subprocess.Popen(  # noqa: S603 - this script and our own test stack
            [
                sys.executable,
                "-m",
                "tests.e2e_stack",
                "app",
                "--port",
                "8100",
                "--tms",
                TMS,
                "--load-test",
            ],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=log,
        ),
    ]
    try:
        for url in (f"{TMS}/stats", f"{APP}/healthz"):
            for _ in range(120):
                try:
                    httpx.get(url, headers=STATS_AUTH, timeout=2).raise_for_status()
                    break
                except httpx.HTTPError:
                    time.sleep(1)
            else:
                raise SystemExit(f"{url} did not come up; see load_test.log")
        asyncio.run(drive(args.users, args.minutes * 60, args.one_key))
    finally:
        for server in servers:
            server.terminate()
        log.close()


if __name__ == "__main__":
    main()
