"""Per-broker async token bucket. Brokers are rate-limited; respect it."""

import asyncio
import time


class AsyncTokenBucket:
    def __init__(self, rate_per_second: float, capacity: float | None = None) -> None:
        self._rate = rate_per_second
        self._capacity = capacity if capacity is not None else rate_per_second
        self._tokens = self._capacity
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(
                    self._capacity, self._tokens + (now - self._updated) * self._rate
                )
                self._updated = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                wait = (1 - self._tokens) / self._rate
                await asyncio.sleep(wait)


class BrokerRateLimiter:
    """Registry of shared buckets keyed by broker name."""

    def __init__(self, limits: dict[str, float]) -> None:
        self._buckets = {name: AsyncTokenBucket(rate) for name, rate in limits.items()}

    async def acquire(self, broker: str) -> None:
        bucket = self._buckets.get(broker)
        if bucket is not None:
            await bucket.acquire()


# Kite: 10 req/s shared across all accounts on the same API key; quote 1/s.
# Angel/Upstox limits are validated during entitlement checks; conservative defaults.
default_limiter = BrokerRateLimiter({"kite": 8.0, "angel_one": 1.0, "upstox": 8.0, "groww": 10.0})
