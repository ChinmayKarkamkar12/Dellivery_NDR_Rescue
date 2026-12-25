"""A fake TMS that follows docs/tms-api.md, plus a transport that breaks it on purpose.

Responses, statuses and error codes match what the real sandbox returned on 2026-12-21.
Run it over real HTTP, with PYTHONPATH=backend set:
    uv run uvicorn tests.fake_tms:app --app-dir . --port 8900
"""

import asyncio
import time
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from app.tms.dates import allowed_reattempt_dates
from tests.factories import ndr_event


def refusal(status: int, code: str) -> HTTPException:
    return HTTPException(status, code)


def serviceable(pincode: str) -> bool:
    return len(pincode) == 6 and not pincode.startswith("9")


class FakeTms:
    def __init__(
        self,
        ndr_count: int = 5,
        *,
        dedupe: bool = True,
        rate_limit: int | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.dedupe = dedupe
        self.rate_limit = rate_limit
        self.now = now
        self.ndrs = [ndr_event(n).model_dump(mode="json") for n in range(1, ndr_count + 1)]
        self.shipments: dict[str, dict[str, Any]] = {}
        self.writes: list[tuple[str, str]] = []  # (awb, action), one per write really applied
        self.hidden_fields: set[str] = set()  # left out of shipment responses
        self.seen_keys: dict[str, set[str]] = defaultdict(set)  # awb -> keys sent
        self._answers: dict[str, dict[str, Any]] = {}
        self._calls: dict[str, deque[float]] = defaultdict(deque)
        for ndr in self.ndrs:
            self._add_shipment(ndr)
        self.app = self._build()

    def _add_shipment(self, ndr: dict[str, Any]) -> None:
        self.shipments[ndr["awb"]] = {
            "awb": ndr["awb"],
            "status": "NDR",
            "payment_mode": ndr["payment_mode"],
            "address": ndr["address"],
            "payment_link": None,
            "next_attempt": None,
            "opted_out": False,
            "timeline": [],
        }

    def _apply(
        self, awb: str, action: str, key: str | None, changes: dict[str, Any]
    ) -> dict[str, Any]:
        if awb not in self.shipments:
            raise refusal(404, "NOT_FOUND")
        if key:
            self.seen_keys[awb].add(key)
            if self.dedupe and key in self._answers:
                return self._answers[key]
        if action == "reattempt" and self.shipments[awb]["opted_out"]:
            raise refusal(409, "OPTED_OUT")
        self.shipments[awb].update(changes)
        self.writes.append((awb, action))
        if key:
            self._answers[key] = dict(self.shipments[awb])
        return dict(self.shipments[awb])

    def _build(self) -> FastAPI:
        app = FastAPI()

        @app.exception_handler(HTTPException)
        async def as_tms_error(_: Request, error: HTTPException) -> JSONResponse:
            return JSONResponse({"error": {"code": error.detail, "message": ""}}, error.status_code)

        Key = Header(default=None, alias="Idempotency-Key")

        @app.middleware("http")
        async def auth_and_limit(request: Request, call_next: Any) -> Any:
            if request.url.path == "/v1/sandbox/tenants":
                return await call_next(request)
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer ") or auth.removeprefix("Bearer ") == "rejected-key":
                return JSONResponse({"error": "unauthorized"}, 401)
            if self.rate_limit is not None:
                calls, now = self._calls[auth], time.monotonic()
                while calls and calls[0] <= now - 60:
                    calls.popleft()
                if len(calls) >= self.rate_limit:
                    wait = str(int(60 - (now - calls[0])) + 1)
                    return JSONResponse({"error": "slow down"}, 429, {"Retry-After": wait})
                calls.append(now)
            return await call_next(request)

        @app.post("/v1/sandbox/tenants")
        async def tenant(body: dict[str, Any]) -> dict[str, Any]:
            return {"name": body["name"], "api_key": "fake-key"}

        @app.get("/v1/ndr")
        async def list_ndrs(
            page: int = 1, per_page: int = 50, awb: str | None = None, status: str = "open"
        ) -> dict[str, Any]:
            def listed(ndr: dict[str, Any]) -> bool:
                if awb is not None:
                    return bool(ndr["awb"] == awb)
                is_open: bool = self.shipments[ndr["awb"]]["status"] == "NDR"
                return is_open == (status == "open")

            found = [ndr for ndr in self.ndrs if listed(ndr)]
            end = page * per_page
            return {
                "data": found[end - per_page : end],
                "page": page,
                "per_page": per_page,
                "total": len(found),
                "next_page": page + 1 if end < len(found) else None,
            }

        @app.get("/v1/shipments/{awb}")
        async def shipment(awb: str) -> dict[str, Any]:
            if awb not in self.shipments:
                raise refusal(404, "NOT_FOUND")
            shipment = self.shipments[awb]
            return {k: v for k, v in shipment.items() if k not in self.hidden_fields}

        @app.post("/v1/shipments/{awb}/reattempt")
        async def reattempt(awb: str, body: dict[str, Any], key: str | None = Key) -> Any:
            if date.fromisoformat(body["date"]) not in allowed_reattempt_dates(self.now()):
                raise refusal(422, "BAD_DATE")
            booked = {"date": body["date"], "slot": body["slot"]}
            return self._apply(
                awb, "reattempt", key, {"next_attempt": booked, "status": "REATTEMPT_SCHEDULED"}
            )

        @app.post("/v1/shipments/{awb}/address")
        async def address(awb: str, body: dict[str, Any], key: str | None = Key) -> Any:
            if len(body["pincode"]) != 6:
                raise refusal(422, "BAD_PINCODE")
            if not serviceable(body["pincode"]):
                raise refusal(422, "NOT_SERVICEABLE")
            return self._apply(awb, "address", key, {"address": body})

        @app.post("/v1/shipments/{awb}/payment-mode")
        async def payment(awb: str, body: dict[str, Any], key: str | None = Key) -> Any:
            return self._apply(
                awb,
                "payment-mode",
                key,
                {"payment_mode": "PREPAID_PENDING", "payment_link": f"https://pay.example/{awb}"},
            )

        @app.post("/v1/shipments/{awb}/rto")
        async def rto(awb: str, body: dict[str, Any], key: str | None = Key) -> Any:
            return self._apply(awb, "rto", key, {"status": "RTO_CONFIRMED"})

        @app.post("/v1/shipments/{awb}/opt-out")
        async def opt_out(awb: str, key: str | None = Key) -> Any:
            return self._apply(awb, "opt-out", key, {"opted_out": True})

        @app.get("/v1/pincodes/{pincode}")
        async def pincode(pincode: str) -> dict[str, Any]:
            return {
                "pincode": pincode,
                "valid": len(pincode) == 6,
                "serviceable": serviceable(pincode),
            }

        @app.post("/v1/sandbox/ndr")
        async def create_ndr(body: dict[str, Any]) -> dict[str, Any]:
            ndr = ndr_event(len(self.ndrs) + 1, reason_code=body["reason_code"])
            payload = ndr.model_dump(mode="json")
            # The sandbox sets the customer's language from the request.
            payload["customer"]["preferred_language"] = body.get("language")
            self.ndrs.append(payload)
            self._add_shipment(self.ndrs[-1])
            return self.ndrs[-1]

        return app


class Fault(StrEnum):
    NONE = "none"
    ERROR_BEFORE = "500, not applied"
    ERROR_AFTER = "500, but applied"
    LOST_RESPONSE = "applied, response lost"
    TIMEOUT_BEFORE = "timed out, not applied"
    NO_CONNECTION = "could not connect"
    RATE_LIMITED = "429"
    REFUSED = "409"
    SLOW = "slow, then applied"  # gives a test time to kill the sender mid-write


class FaultyTransport(httpx.AsyncBaseTransport):
    """Sends requests to the fake, except where `choose` says to break one."""

    def __init__(self, app: FastAPI, choose: Callable[[httpx.Request], Fault]) -> None:
        self._inner = httpx.ASGITransport(app=app)
        self._choose = choose
        self.requests: list[tuple[str, str, Fault]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        fault = self._choose(request)
        self.requests.append((request.method, request.url.path, fault))
        match fault:
            case Fault.NO_CONNECTION:
                raise httpx.ConnectError("refused", request=request)
            case Fault.TIMEOUT_BEFORE:
                raise httpx.ReadTimeout("timeout", request=request)
            case Fault.ERROR_BEFORE:
                return httpx.Response(500, request=request)
            case Fault.RATE_LIMITED:
                return httpx.Response(429, headers={"Retry-After": "0"}, request=request)
            case Fault.REFUSED:
                return httpx.Response(409, request=request)
        if fault is Fault.SLOW:
            await asyncio.sleep(0.05)
        response = await self._inner.handle_async_request(request)
        if fault is Fault.LOST_RESPONSE:
            raise httpx.ReadTimeout("lost", request=request)
        if fault is Fault.ERROR_AFTER:
            return httpx.Response(500, request=request)
        return response


def script(*faults: Fault) -> Callable[[httpx.Request], Fault]:
    """These faults in order, then none."""
    remaining = iter(faults)
    return lambda _request: next(remaining, Fault.NONE)


def on_writes(*faults: Fault) -> Callable[[httpx.Request], Fault]:
    """These faults on the writes (POSTs) in order; reads always work."""
    remaining = iter(faults)
    return lambda request: next(remaining, Fault.NONE) if request.method == "POST" else Fault.NONE


app = FakeTms(2000, rate_limit=30).app
