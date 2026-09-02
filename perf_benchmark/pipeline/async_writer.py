from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import partial
from typing import Any, Protocol

class BatchBackend(Protocol):
    def open(self) -> None: ...
    def write_batch(self, items: list[object]) -> None: ...
    def close(self) -> None: ...


class BatchWriterOverloaded(RuntimeError):
    """The background writer cannot accept another item without waiting."""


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

    def submit(self, item: object) -> None:
        if self.closed:
            raise RuntimeError("batch writer is closed")
        self._raise_error()
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull as exc:
            raise BatchWriterOverloaded(
                "background writer queue is full; measurement is invalid"
            ) from exc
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
        self.closed = True
        failure: BaseException | None = None
        try:
            await self.flush()
        except BaseException as exc:
            failure = exc
        if self.task is not None:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(self.executor, self.backend.close)
        except BaseException as exc:
            failure = failure or exc
        self.executor.shutdown(wait=True)
        if failure is not None:
            raise failure

    async def _work(self) -> None:
        while True:
            first = await self.queue.get()
            batch = [first]
            while len(batch) < self.batch_size:
                try:
                    item = self.queue.get_nowait()
                except asyncio.QueueEmpty:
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


__all__ = ["AsyncBatchWriter", "BatchBackend", "BatchWriterOverloaded"]
