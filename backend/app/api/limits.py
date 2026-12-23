"""Counting requests in Redis, to bound what one visitor, and everyone together, can ask."""

import time

from fastapi import Request
from redis.asyncio import Redis


def client_address(request: Request) -> str:
    """The visitor, behind a proxy or not.

    A host's proxy puts the visitor first in X-Forwarded-For. A caller can make that header
    up, so anything that matters also has a limit across all callers.
    """
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded[:64] or (request.client.host if request.client else "unknown")


async def count(redis: Redis, name: str, window_s: int) -> int:
    """Add one to `name` in the current window and return the new total."""
    key = f"{name}:{int(time.time() // window_s)}"
    total = int(await redis.incr(key))
    await redis.expire(key, window_s)
    return total
