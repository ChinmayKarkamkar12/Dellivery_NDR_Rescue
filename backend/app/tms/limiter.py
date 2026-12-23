"""Rate limiter shared by every process that uses the same TMS key.

A sliding window, not a token bucket: a bucket allows a full burst and then a full refill, which
is nearly twice the limit inside one 60-second window.
"""

import uuid
from dataclasses import dataclass
from enum import StrEnum

from redis.asyncio import Redis


class Priority(StrEnum):
    WRITE = "write"  # a confirmed outcome on its way to the TMS
    LIVE = "live"  # someone is waiting for a reply
    BACKGROUND = "background"


@dataclass(frozen=True)
class LimiterConfig:
    limit: int = 28  # the TMS allows 30
    live_reserve: int = 8  # slots background work may not use
    # Slots only confirmed writes may use. Without them a stream of new conversations takes
    # every slot as it frees, and customers who already said yes are never written.
    write_reserve: int = 4
    window_ms: int = 61_000  # over 60 s, because requests don't all take equally long to arrive


# Uses the Redis clock, so processes with different clocks still agree.
_ACQUIRE = """
local now = redis.call('TIME')
now = now[1] * 1000 + math.floor(now[2] / 1000)
local paused = redis.call('PTTL', KEYS[2])
if paused > 0 then return paused end
local window, limit = tonumber(ARGV[1]), tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
local used = redis.call('ZCARD', KEYS[1])
if used < limit then
  redis.call('ZADD', KEYS[1], now, ARGV[3])
  redis.call('PEXPIRE', KEYS[1], window)
  return 0
end
local blocker = redis.call('ZRANGE', KEYS[1], used - limit, used - limit, 'WITHSCORES')
return math.max(1, blocker[2] + window - now + 1)
"""


_FREE = """
local now = redis.call('TIME')
now = now[1] * 1000 + math.floor(now[2] / 1000)
if redis.call('PTTL', KEYS[2]) > 0 then return 0 end
local used = redis.call('ZCOUNT', KEYS[1], '(' .. (now - tonumber(ARGV[1])), '+inf')
return math.max(0, tonumber(ARGV[2]) - used)
"""


class RateLimiter:
    def __init__(self, redis: Redis, account_ref: str, config: LimiterConfig | None = None) -> None:
        self._config = config or LimiterConfig()
        self._redis = redis
        self._keys = [f"tms:{{{account_ref}}}:window", f"tms:{{{account_ref}}}:paused"]

    def _limit_for(self, priority: Priority) -> int:
        held_back = {
            Priority.WRITE: 0,
            Priority.LIVE: self._config.write_reserve,
            Priority.BACKGROUND: self._config.live_reserve,
        }
        return self._config.limit - held_back[priority]

    async def free(self, priority: Priority) -> int:
        """Slots open right now, without taking one."""
        limit = self._limit_for(priority)
        return int(
            await self._redis.eval(_FREE, 2, *self._keys, str(self._config.window_ms), str(limit))
        )

    async def try_acquire(self, priority: Priority) -> float:
        """Take a slot and return 0, or return the seconds to wait before trying again."""
        limit = self._limit_for(priority)
        wait_ms = await self._redis.eval(
            _ACQUIRE, 2, *self._keys, str(self._config.window_ms), str(limit), uuid.uuid4().hex
        )
        return float(wait_ms) / 1000

    async def pause(self, seconds: float) -> None:
        """Stop every process using this key, after the TMS sent a 429."""
        await self._redis.set(self._keys[1], "1", px=max(1, int(seconds * 1000)))
