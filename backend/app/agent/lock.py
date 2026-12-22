"""Serialises the turns of one conversation, across processes."""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from redis.asyncio import Redis

_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


class LockTimeout(Exception):
    """Another turn held the conversation for longer than we could wait."""


class ConversationLock:
    def __init__(self, redis: Redis, hold_s: float = 45, wait_s: float = 40) -> None:
        # hold_s outlasts a whole turn, write-back wait included; it only matters after a crash.
        self._redis = redis
        self._hold_ms = int(hold_s * 1000)
        self._wait_s = wait_s

    async def is_held(self, conversation_id: uuid.UUID) -> bool:
        """A turn is running: the chat page shows the agent typing."""
        return bool(await self._redis.exists(self._key(conversation_id)))

    @staticmethod
    def _key(conversation_id: uuid.UUID) -> str:
        return f"lock:conversation:{conversation_id}"

    @asynccontextmanager
    async def hold(self, conversation_id: uuid.UUID) -> AsyncIterator[None]:
        key = self._key(conversation_id)
        token = uuid.uuid4().hex
        deadline = time.monotonic() + self._wait_s
        delay = 0.02
        while not await self._redis.set(key, token, nx=True, px=self._hold_ms):
            if time.monotonic() >= deadline:
                raise LockTimeout(str(conversation_id))
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 0.2)
        try:
            yield
        finally:
            await self._redis.eval(_RELEASE, 1, key, token)
