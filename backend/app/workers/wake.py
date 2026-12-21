"""Lets the web process tell the poller to look now instead of waiting for its timer."""

import time

from redis.asyncio import Redis

_MAX_BLOCK_S = 3.0  # must stay under the Redis client's socket timeout


class WakeSignal:
    def __init__(self, redis: Redis, account_ref: str) -> None:
        self._redis = redis
        self._key = f"tms:{{{account_ref}}}:wake"

    async def send(self) -> None:
        """Any number of signals before the poller looks count as one."""
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.lpush(self._key, "1")
            pipe.ltrim(self._key, 0, 0)
            pipe.expire(self._key, 3600)
            await pipe.execute()

    async def wait(self, timeout_s: float) -> bool:
        """True as soon as a signal arrives, False after `timeout_s` without one."""
        end = time.monotonic() + timeout_s
        while (left := end - time.monotonic()) > 0:
            # At least 50 ms, because a timeout of 0 means "for ever".
            if await self._redis.blpop([self._key], timeout=max(0.05, min(left, _MAX_BLOCK_S))):
                return True
        return False
