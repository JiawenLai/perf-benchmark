from __future__ import annotations

import asyncio
import time


class SystemClock:
    def monotonic_ns(self) -> int:
        return time.monotonic_ns()

    async def sleep_until(self, due_ns: int) -> None:
        delay = (due_ns - self.monotonic_ns()) / 1e9
        if delay > 0:
            await asyncio.sleep(delay)

