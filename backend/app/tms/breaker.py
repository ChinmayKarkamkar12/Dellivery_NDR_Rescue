"""Circuit breaker: stop calling a TMS that is down, then probe it with one call."""

import time
from collections.abc import Callable


class CircuitBreaker:
    """Opens after `threshold` failures in a row, all within `window_s`.

    Counting only consecutive failures matters here: the TMS fails now and then on a normal
    day, and a plain failure count would cut it off while most calls still work.
    """

    def __init__(
        self,
        threshold: int = 5,
        window_s: float = 30,
        cooldown_s: float = 15,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = threshold
        self._window_s = window_s
        self._cooldown_s = cooldown_s
        self._clock = clock
        self._failures: list[float] = []
        self._blocked_until: float | None = None

    def allow(self) -> bool:
        if self._blocked_until is None:
            return True
        if self._clock() < self._blocked_until:
            return False
        # Half-open: let this call probe, and hold the others back until it reports. The
        # new deadline also covers a probe that is cancelled and never reports.
        self._blocked_until = self._clock() + self._cooldown_s
        return True

    def record_success(self) -> None:
        self._failures.clear()
        self._blocked_until = None

    def record_failure(self) -> None:
        now = self._clock()
        self._failures = [at for at in self._failures if now - at < self._window_s] + [now]
        if self._blocked_until is not None or len(self._failures) >= self._threshold:
            self._blocked_until = now + self._cooldown_s
