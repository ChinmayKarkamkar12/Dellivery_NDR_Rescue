"""A scripted LLM provider for tests: no network, no real model."""

import asyncio
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.llm.providers import next_midnight
from app.llm.types import Message, Price, ProviderError, ProviderReply

OK = '{"answer": "yes"}'


class Hang:
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds


Step = str | ProviderError | Hang


class ScriptedProvider:
    """Answers by key: each key has a list of steps, the last one repeats."""

    def __init__(self, name: str, script: Mapping[str, Sequence[Step]]) -> None:
        self.name = name
        self.model = f"{name}-model"
        self.price = Price(Decimal("0.25"), Decimal("1.50"))
        self._script = {key: list(steps) for key, steps in script.items()}
        self.calls: list[tuple[str, list[Message]]] = []
        self._used: defaultdict[str, int] = defaultdict(int)

    async def complete(
        self,
        key: str,
        system: str,
        messages: Sequence[Message],
        json_schema: Mapping[str, Any],
        timeout_s: float,
    ) -> ProviderReply:
        self.calls.append((key, list(messages)))
        steps = self._script[key]
        step = steps[min(self._used[key], len(steps) - 1)]
        self._used[key] += 1
        if isinstance(step, Hang):
            await asyncio.sleep(step.seconds)
            step = OK
        if isinstance(step, ProviderError):
            raise step
        return ProviderReply(step, self.model, 50, 5)

    def quota_resets_at(self, now: datetime) -> datetime:
        return next_midnight(now)

    def keys_called(self) -> list[str]:
        return [key for key, _ in self.calls]
