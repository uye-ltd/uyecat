import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic


class AsyncTokenBucket:
    """Coroutine-safe token bucket smoothing outbound request rate."""

    def __init__(
        self,
        rate: float,
        capacity: float | None = None,
        *,
        time_source: Callable[[], float] = monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if rate <= 0:
            raise ValueError("rate must be positive")
        self._rate = rate
        self._capacity = capacity if capacity is not None else max(rate, 1.0)
        self._tokens = self._capacity
        self._time = time_source
        self._sleep = sleep
        self._updated_at = time_source()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: float = 1.0) -> None:
        """Wait until *tokens* are available, then consume them."""
        if tokens > self._capacity:
            raise ValueError("cannot acquire more tokens than the bucket capacity")
        async with self._lock:
            self._refill()
            deficit = tokens - self._tokens
            if deficit > 0:
                await self._sleep(deficit / self._rate)
                self._refill()
            self._tokens -= tokens

    def _refill(self) -> None:
        now = self._time()
        elapsed = max(0.0, now - self._updated_at)
        self._updated_at = now
        self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
