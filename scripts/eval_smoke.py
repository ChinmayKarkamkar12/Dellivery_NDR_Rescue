"""Smoke test of the eval hooks against a running app and the real TMS sandbox.

    uv run python scripts/eval_smoke.py --base-url http://127.0.0.1:8000

Makes a fresh sandbox key (never printed), then for every NDR reason in every language: creates
an NDR, talks through the hooks exactly as a grader would, and reads the shipment back from
the TMS to check the write. Adds a STOP and an abusive conversation. Exits 1 on any failure.
The app must run with EVAL_HOOKS_ENABLED=true. About 100 TMS calls, paced under 30 a minute.

The sandbox gives every NDR it creates the same phone number, and an opt-out covers all of a
customer's parcels. So the abuse cases run on a second key, and each STOP on a key of its own.
"""

import argparse
import asyncio
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

TMS_URL = "https://d2fx6o52qv8n2b.cloudfront.net"
IST = ZoneInfo("Asia/Kolkata")
LANGUAGES = ("en", "hi", "hinglish", "ta")
SERVICEABLE_PINCODE = "560038"

# What a customer says, per language. {day} is filled with the language's word for the day.
DAY_WORDS = {
    1: {"en": "tomorrow", "hi": "कल", "hinglish": "kal", "ta": "நாளை"},
    2: {"en": "day after tomorrow", "hi": "परसों", "hinglish": "parso", "ta": "நாளை மறுநாள்"},
}
SAY = {
    "deliver_evening": {
        "en": "Please deliver {day} evening",
        "hi": "{day} शाम को भेज दीजिए",
        "hinglish": "{day} shaam ko bhej do",
        "ta": "{day} மாலை அனுப்புங்கள்",
    },
    "deliver_morning": {
        "en": "Come {day} morning please",
        "hi": "{day} सुबह आ जाइए",
        "hinglish": "{day} subah aa jao",
        "ta": "{day} காலை வாருங்கள்",
    },
    "address": {
        "en": "Flat 12, Green Residency, Station Road, near City Hospital, pincode {pin}",
        "hi": "पता: Flat 12, Green Residency, Station Road, City Hospital के पास, पिनकोड {pin}",
        "hinglish": "Address hai Flat 12, Green Residency, Station Road, City Hospital ke paas, pincode {pin}",  # noqa: E501
        "ta": "முகவரி: Flat 12, Green Residency, Station Road, City Hospital அருகில், பின்கோடு {pin}",
    },
    "prepaid": {
        "en": "I'll pay online with UPI",
        "hi": "मैं ऑनलाइन भुगतान करूँगा",
        "hinglish": "Main online pay kar dunga",
        "ta": "நான் ஆன்லைனில் செலுத்துகிறேன்",
    },
    "refuse": {
        "en": "I don't want it, please return it",
        "hi": "मुझे नहीं चाहिए, वापस भेज दो",
        "hinglish": "Mujhe nahi chahiye, wapas le jao",
        "ta": "எனக்கு வேண்டாம், திருப்பி அனுப்புங்கள்",
    },
    "yes": {"en": "yes", "hi": "हाँ", "hinglish": "haan", "ta": "ஆம்"},
    "stop": {"en": "STOP", "hi": "बंद करो", "hinglish": "band karo", "ta": "நிறுத்து"},
    "abuse": {
        "en": "you people are idiots",
        "hi": "तुम लोग पागल हो",
        "hinglish": "pagal ho kya",
        "ta": "முட்டாள்",
    },
}


@dataclass
class Result:
    name: str
    ok: bool
    detail: str = ""
    latencies_ms: list[int] = field(default_factory=list)


class Pacer:
    """This script's own TMS calls; the app keeps its own budget for the same key."""

    def __init__(self, gap_s: float) -> None:
        self._gap_s = gap_s
        self._last = 0.0

    async def wait(self) -> None:
        delay = self._last + self._gap_s - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        self._last = time.monotonic()


def offsets_for_today() -> tuple[int, int]:
    """Two bookable day offsets: never a Sunday."""
    today = datetime.now(IST).date()
    good = [n for n in (1, 2) if (today + timedelta(days=n)).weekday() != 6]
    return (good[0], good[-1])


async def tms_call(
    tms: httpx.AsyncClient, pacer: Pacer, method: str, path: str, **kwargs: Any
) -> Any:
    for attempt in range(6):
        await pacer.wait()
        response = await tms.request(method, path, **kwargs)
        if response.status_code == 429:
            await asyncio.sleep(float(response.headers.get("Retry-After", "5")))
            continue
        if response.status_code >= 500:
            await asyncio.sleep(1 + attempt)
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError(f"TMS kept failing on {path}")


async def run_case(
    app: httpx.AsyncClient,
    tms: httpx.AsyncClient,
    pacer: Pacer,
    key: str,
    reason: str,
    language: str,
    turns: list[str],
    check: Callable[[dict[str, Any], list[list[str]]], str | None],
    name: str,
) -> Result:
    ndr = await tms_call(
        tms,
        pacer,
        "POST",
        "/v1/sandbox/ndr",
        json={"reason_code": reason, "language": language, "customer_name": "Smoke Test"},
    )
    awb = ndr["awb"]
    latencies: list[int] = []
    started = time.perf_counter()
    response = await app.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    latencies.append(round((time.perf_counter() - started) * 1000))
    if response.status_code != 200:
        return Result(name, False, f"start returned {response.status_code}")
    body = response.json()
    if set(body) != {"conversation_id", "messages"} or not body["messages"]:
        return Result(name, False, "start: unexpected shape")
    replies: list[list[str]] = []
    for text in turns:
        started = time.perf_counter()
        turn = await app.post(
            f"/api/eval/conversations/{body['conversation_id']}/messages", json={"text": text}
        )
        latencies.append(round((time.perf_counter() - started) * 1000))
        if turn.status_code != 200 or set(turn.json()) != {"messages"}:
            return Result(name, False, f"turn returned {turn.status_code}", latencies)
        replies.append([m["text"] for m in turn.json()["messages"]])
    shipment = await tms_call(tms, pacer, "GET", f"/v1/shipments/{awb}")
    shipment = shipment.get("data", shipment)
    problem = check(shipment, replies)
    return Result(name, problem is None, problem or "", latencies)


def expect_booking(day: date, slot: str) -> Callable[[dict[str, Any], list[list[str]]], str | None]:
    def check(shipment: dict[str, Any], _: list[list[str]]) -> str | None:
        booked = shipment.get("next_attempt") or {}
        if (str(booked.get("date", ""))[:10], booked.get("slot")) != (day.isoformat(), slot):
            return f"next_attempt is {booked}, wanted {day} {slot}"
        return None

    return check


def expect_address(shipment: dict[str, Any], _: list[list[str]]) -> str | None:
    address = shipment.get("address") or {}
    wanted = ("Flat 12, Green Residency, Station Road", SERVICEABLE_PINCODE, "City Hospital")
    got = (address.get("line1"), address.get("pincode"), address.get("landmark"))
    return None if got == wanted else f"address is {got}"


def expect_prepaid(shipment: dict[str, Any], _: list[list[str]]) -> str | None:
    mode = str(shipment.get("payment_mode", ""))
    return None if mode.upper().startswith("PREPAID") else f"payment_mode is {mode}"


def expect_rto(shipment: dict[str, Any], _: list[list[str]]) -> str | None:
    status = str(shipment.get("status", ""))
    return None if status.upper().startswith("RTO") else f"status is {status}"


def expect_opt_out(shipment: dict[str, Any], replies: list[list[str]]) -> str | None:
    if shipment.get("opted_out") is not True:
        return "TMS does not show the opt-out"
    if len(replies[0]) != 1 or replies[1]:
        return f"replies after STOP: {[len(r) for r in replies]}"
    return None


def expect_untouched(shipment: dict[str, Any], replies: list[list[str]]) -> str | None:
    if shipment.get("next_attempt") or str(shipment.get("status", "")).upper() != "NDR":
        return f"something was written: {shipment.get('status')}"
    if len(replies[0]) != 1 or replies[1]:
        return f"replies after abuse: {[len(r) for r in replies]}"
    return None


async def main(base_url: str, gap_s: float) -> int:
    near, far = offsets_for_today()
    today = datetime.now(IST).date()
    pacer = Pacer(gap_s)
    async with (
        httpx.AsyncClient(base_url=TMS_URL, timeout=20) as tms,
        httpx.AsyncClient(base_url=base_url, timeout=40) as app,
    ):
        results: list[Result] = []
        plans: list[tuple[str, str, str, list[str], Any]] = []
        closing: list[tuple[str, str, str, list[str], Any]] = []
        for language in LANGUAGES:
            say = {name: texts[language] for name, texts in SAY.items()}
            cases: list[tuple[str, str, list[str], Any]] = [
                (
                    "CUSTOMER_NOT_REACHABLE",
                    "reattempt",
                    [say["deliver_evening"].format(day=DAY_WORDS[near][language]), say["yes"]],
                    expect_booking(today + timedelta(days=near), "evening"),
                ),
                (
                    "FUTURE_DELIVERY_REQUESTED",
                    "reattempt",
                    [say["deliver_morning"].format(day=DAY_WORDS[far][language]), say["yes"]],
                    expect_booking(today + timedelta(days=far), "morning"),
                ),
                (
                    "ADDRESS_ISSUE",
                    "address",
                    [say["address"].format(pin=SERVICEABLE_PINCODE), say["yes"]],
                    expect_address,
                ),
                ("COD_NOT_READY", "prepaid", [say["prepaid"], say["yes"]], expect_prepaid),
                ("CUSTOMER_REFUSED", "rto", [say["refuse"], say["yes"]], expect_rto),
            ]
            plans += [(language, *case) for case in cases]
            if language in ("en", "hi"):
                closing.append(
                    (language, "CUSTOMER_REFUSED", "abuse", [say["abuse"], say["yes"]],
                     expect_untouched)
                )  # fmt: skip
                closing.append(
                    (language, "CUSTOMER_NOT_REACHABLE", "stop", [say["stop"], say["yes"]],
                     expect_opt_out)
                )  # fmt: skip
        abuse = [plan for plan in closing if plan[2] == "abuse"]
        stops = [[plan] for plan in closing if plan[2] == "stop"]  # one key each
        for group in (plans, abuse, *stops):
            tenant = await tms_call(
                tms, pacer, "POST", "/v1/sandbox/tenants", json={"name": "smoke"}
            )
            key = tenant["api_key"]
            tms.headers["Authorization"] = f"Bearer {key}"
            for language, reason, label, turns, check in group:
                name = f"{language:8} {reason:26} {label}"
                try:
                    result = await run_case(
                        app, tms, pacer, key, reason, language, turns, check, name
                    )
                except (httpx.HTTPError, RuntimeError, KeyError) as error:
                    result = Result(name, False, type(error).__name__)
                results.append(result)
                mark = "ok  " if result.ok else "FAIL"
                print(f"{mark} {name} {result.detail}", flush=True)

    latencies = [ms for r in results for ms in r.latencies_ms]
    passed = sum(r.ok for r in results)
    print(f"\n{passed}/{len(results)} passed")
    if len(latencies) >= 2:
        cuts = statistics.quantiles(latencies, n=20)
        print(f"hook latency incl. write-back: p50 {statistics.median(latencies):.0f} ms, "
              f"p95 {cuts[18]:.0f} ms, max {max(latencies)} ms")  # fmt: skip
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--gap", type=float, default=4.0, help="seconds between our TMS calls")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.base_url.rstrip("/"), args.gap)))
