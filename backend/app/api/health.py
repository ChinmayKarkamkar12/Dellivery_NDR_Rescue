import asyncio
from collections.abc import Awaitable
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from app.core.db import ping_database
from app.core.logging import get_logger
from app.core.redis import ping_redis

router = APIRouter(tags=["health"])
logger = get_logger(__name__)

CheckResult = Literal["ok", "unavailable"]


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: CheckResult
    checks: dict[str, CheckResult]


async def _check(name: str, ping: Awaitable[None], timeout_s: float) -> CheckResult:
    try:
        async with asyncio.timeout(timeout_s):
            await ping
    except Exception as exc:  # noqa: BLE001 - any failure at all means "not ready"
        # Only the type: driver messages can include hosts and user names.
        logger.warning("readiness_check_failed", dependency=name, error=type(exc).__name__)
        return "unavailable"
    return "ok"


@router.get("/healthz")
async def healthz() -> Health:
    """The process is up. Checks no dependencies, so an outage doesn't cause restarts."""
    return Health()


@router.get("/readyz", responses={503: {"model": Readiness}})
async def readyz(request: Request, response: Response) -> Readiness:
    """Postgres and Redis are reachable."""
    state = request.app.state
    timeout_s: float = state.settings.readiness_timeout_s
    database, redis = await asyncio.gather(
        _check("database", ping_database(state.engine), timeout_s),
        _check("redis", ping_redis(state.redis), timeout_s),
    )
    ready = database == "ok" and redis == "ok"
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Readiness(
        status="ok" if ready else "unavailable",
        checks={"database": database, "redis": redis},
    )
