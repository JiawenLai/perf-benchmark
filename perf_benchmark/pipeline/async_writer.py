from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Protocol

_STOP = object()


class BatchBackend(Protocol):
    def open(self) -> None: ...
    def write_batch(self, items: list[object]) -> None: ...
    def close(self) -> None: ...


class AsyncBatchWriter:
    def __init__(self, backend: BatchBackend, *, capacity: int, batch_size: int = 100) -> None:
        self.backend = backend
        self.queue: asyncio.Queue[object] = asyncio.Queue(maxsize=capacity)
        self.batch_size = batch_size
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.task: asyncio.Task[None] | None = None
        self.error: BaseException | None = None
        self.closed = False

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self.executor, self.backend.open)
        self.task = asyncio.create_task(self._work())

    async def submit(self, item: object) -> None:
        self._raise_error()
        await self.queue.put(item)
        self._raise_error()

    async def flush(self) -> None:
        await self.queue.join()
        self._raise_error()

    async def call(self, function, *args) -> Any:
        await self.flush()
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(self.executor, partial(function, *args))
        self._raise_error()
        return result

    async def close(self) -> None:
        if self.closed:
            return
        failure: BaseException | None = None
        try:
            await self.flush()
        except BaseException as exc:
            failure = exc
        if self.task is not None:
            await self.queue.put(_STOP)
            await self.task
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(self.executor, self.backend.close)
        except BaseException as exc:
            failure = failure or exc
        self.executor.shutdown(wait=True)
        self.closed = True
        if failure is not None:
            raise failure

    async def _work(self) -> None:
        while True:
            first = await self.queue.get()
            if first is _STOP:
                self.queue.task_done()
                return
            batch = [first]
            while len(batch) < self.batch_size:
                try:
                    item = self.queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if item is _STOP:
                    self.queue.task_done()
                    break
                batch.append(item)
            try:
                if self.error is None:
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(
                        self.executor, self.backend.write_batch, batch
                    )
            except BaseException as exc:
                self.error = exc
            finally:
                for _ in batch:
                    self.queue.task_done()

    def _raise_error(self) -> None:
        if self.error is not None:
            raise self.error


__all__ = ["AsyncBatchWriter", "BatchBackend"]
