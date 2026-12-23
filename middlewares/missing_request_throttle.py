from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque


class MissingRequestThrottle:
    """Sliding-window throttle for a single polling worker."""

    def __init__(self, *, limit: int = 3, window_seconds: int = 600) -> None:
        if limit < 1 or window_seconds < 1:
            raise ValueError("Throttle limit and window must be positive")
        self.limit = limit
        self.window_seconds = window_seconds
        self._requests: defaultdict[int, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        async with self._lock:
            requests = self._requests[user_id]
            while requests and requests[0] <= cutoff:
                requests.popleft()

            if len(requests) >= self.limit:
                return False

            requests.append(now)
            if len(self._requests) > 10_000:
                self._requests = defaultdict(
                    deque,
                    {
                        key: values
                        for key, values in self._requests.items()
                        if values and values[-1] > cutoff
                    },
                )
            return True
