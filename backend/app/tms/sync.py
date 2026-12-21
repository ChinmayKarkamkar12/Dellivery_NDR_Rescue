"""Read the NDR list without missing any, using as few calls as possible.

Two facts about the list shape this (docs/tms-api.md):

- New NDRs always join at the end, so checking for them means reading the last page.
- An NDR leaves the list when it closes, and everything after it moves up. Walking forwards would
  skip whatever moved onto a page already read. Walking backwards can only see some twice.
"""

from collections.abc import Awaitable, Callable, Sequence

from redis.asyncio import Redis

from app.tms.client import NdrPage, TmsClient
from app.tms.models import NdrEventPayload

Events = Sequence[NdrEventPayload]


class NdrFeed:
    def __init__(self, client: TmsClient, redis: Redis, account_ref: str) -> None:
        self._client = client
        self._redis = redis
        self._next_key = f"tms:{{{account_ref}}}:sweep:next_page"
        self._done_key = f"tms:{{{account_ref}}}:sweep:done"
        self._end = 1  # the last page, as far as we know

    async def new_at_end(
        self, unseen: Callable[[Events], Awaitable[list[NdrEventPayload]]]
    ) -> list[NdrEventPayload]:
        """NDRs added since the last look, oldest first. One call when there are few or none.

        Store them all in one transaction. Storing only the later ones would hide the rest.
        """
        found: list[NdrEventPayload] = []
        page = await self._last_page()
        while True:
            new = await unseen(page.events)
            found = [*new, *found]
            if not new or page.number == 1:
                return found
            page = await self._client.ndr_page(page.number - 1)

    async def sweep_due(self) -> bool:
        """True while a sweep is unfinished, or if the last one is too old."""
        return not await self._redis.exists(self._done_key)

    async def sweep_page(
        self, handle: Callable[[Events], Awaitable[object]], repeat_after_s: int
    ) -> bool:
        """Do the next page of a sweep over the whole list. Returns True once it is finished.

        A page counts as done only after `handle` returns, so a crash repeats a page but never
        skips one. `handle` must therefore ignore repeats.
        """
        saved = await self._redis.get(self._next_key)
        page = await self._client.ndr_page(int(saved)) if saved else await self._last_page()
        await handle(page.events)
        following = min(page.number - 1, page.last)
        if following >= 1:
            await self._redis.set(self._next_key, following)
            return False
        # Done first: a crash between the two only costs one repeated page next time.
        await self._redis.set(self._done_key, 1, ex=repeat_after_s)
        await self._redis.delete(self._next_key)
        return True

    async def restart_sweep(self) -> None:
        await self._redis.delete(self._next_key, self._done_key)

    async def _last_page(self) -> NdrPage:
        while True:
            page = await self._client.ndr_page(self._end)
            self._end = page.last
            if page.number == page.last:
                return page
