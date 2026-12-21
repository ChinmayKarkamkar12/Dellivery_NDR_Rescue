"""Walk every page of NDRs, picking up where an interrupted run stopped."""

from collections.abc import Awaitable, Callable

from redis.asyncio import Redis

from app.tms.client import TmsClient
from app.tms.models import NdrEventPayload

# Pages shift as NDRs open and close, so an old checkpoint is worse than starting again.
_CHECKPOINT_TTL_S = 600


class SyncCheckpoint:
    def __init__(self, redis: Redis, account_ref: str, status: str = "open") -> None:
        self._redis = redis
        self._key = f"tms:{{{account_ref}}}:sync:{status}"

    async def load(self) -> int:
        return int(await self._redis.get(self._key) or 1)

    async def save(self, next_page: int | None) -> None:
        if next_page is None:
            await self._redis.delete(self._key)
        else:
            await self._redis.set(self._key, next_page, ex=_CHECKPOINT_TTL_S)


async def sync_ndrs(
    client: TmsClient,
    checkpoint: SyncCheckpoint,
    handle: Callable[[list[NdrEventPayload]], Awaitable[object]],
    status: str = "open",
) -> int:
    """Pass every page to `handle`. Returns the number of events handled.

    A page counts as done only after `handle` returns, so after a crash the last page may be
    handled again but is never skipped. `handle` must therefore ignore repeats.
    """
    handled = 0
    page: int | None = await checkpoint.load()
    while page is not None:
        result = await client.ndr_page(page, status)
        await handle(result.events)
        handled += len(result.events)
        page = result.next_page
        await checkpoint.save(page)
    return handled
