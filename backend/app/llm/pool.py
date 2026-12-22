"""API key pool. Each key's health lives in Redis, so every process skips a bad key at once.

A key with no entry is healthy. Any other state is a Redis value that expires when the key
should be tried again, so recovery needs no job.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from pydantic import SecretStr
from redis.asyncio import Redis

from app.llm.types import PoolKey

# A key that failed auth stays out this long; changing the key gives it a new id at once.
DISABLED_FOR_S = 24 * 3600


class KeyState(StrEnum):
    HEALTHY = "healthy"
    COOLING = "cooling"  # rate limited, back after Retry-After
    EXHAUSTED = "exhausted"  # daily quota gone, back after the reset
    DISABLED = "disabled"  # failed auth


# A later expiry wins, so a short cooldown can't cut an exhausted or disabled key short.
_MARK = """
local left = redis.call('PTTL', KEYS[1])
if left >= tonumber(ARGV[2]) then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
return 1
"""


def key_id_for(provider: str, secret: str) -> str:
    """A stable label for a key. 8 hex characters of a hash reveal nothing about a long key."""
    return f"{provider}-{hashlib.sha256(secret.encode()).hexdigest()[:8]}"


def pool_keys(provider: str, secrets: Sequence[str]) -> list[PoolKey]:
    unique = dict.fromkeys(secrets)  # keeps order, drops repeats
    return [PoolKey(provider, key_id_for(provider, s), SecretStr(s)) for s in unique]


@dataclass(frozen=True)
class KeyHealth:
    provider: str
    key_id: str
    state: KeyState
    seconds_left: float | None


class KeyPool:
    def __init__(self, redis: Redis, keys: Sequence[PoolKey]) -> None:
        self._redis = redis
        self._keys = list(keys)

    def _state_key(self, key: PoolKey) -> str:
        return f"llm:key:{key.key_id}"

    async def available(self, provider: str) -> list[PoolKey]:
        """Usable keys of one provider, starting from the next one in turn."""
        keys = [key for key in self._keys if key.provider == provider]
        if not keys:
            return []
        start = (await self._redis.incr(f"llm:rr:{provider}") - 1) % len(keys)
        keys = keys[start:] + keys[:start]
        states = await self._redis.mget([self._state_key(key) for key in keys])
        return [key for key, state in zip(keys, states, strict=True) if state is None]

    async def mark(self, key: PoolKey, state: KeyState, seconds: float) -> None:
        if state is KeyState.HEALTHY:
            await self._redis.delete(self._state_key(key))
            return
        ttl_ms = max(1, int(seconds * 1000))
        await self._redis.eval(_MARK, 1, self._state_key(key), state.value, str(ttl_ms))

    async def health(self) -> list[KeyHealth]:
        """For the console's LLM health card."""
        result = []
        for key in self._keys:
            name = self._state_key(key)
            state, ttl_ms = await self._redis.get(name), await self._redis.pttl(name)
            result.append(
                KeyHealth(
                    provider=key.provider,
                    key_id=key.key_id,
                    state=KeyState(str(state)) if state else KeyState.HEALTHY,
                    seconds_left=ttl_ms / 1000 if state and ttl_ms > 0 else None,
                )
            )
        return result
