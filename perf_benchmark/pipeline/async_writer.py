from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import partial
from typing import Any, Protocol


class BatchBackend(Protocol):
    def open(self) -> None: ...
    def write_batch(self, items: list[object]) -> Any: ...
    def close(self) -> None: ...


class BatchWriterOverloaded(RuntimeError):
    """The background writer cannot accept another item without waiting."""


class AsyncBatchWriter:
    def __init__(
        self,
        backend: BatchBackend,
        *,
        capacity: int = 8192,
        batch_size: int = 100,
        publish: Callable[[Any], Awaitable[None]] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        if capacity <= 0 or not 0 < batch_size <= 100:
            raise ValueError("writer capacity must be positive and batch_size must be in [1, 100]")
        self.backend = backend
        self.queue: asyncio.Queue[object] = asyncio.Queue(maxsize=capacity)
        self.batch_size = batch_size
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.task: asyncio.Task[None] | None = None
        self.error: BaseException | None = None
        self.rejection: BatchWriterOverloaded | None = None
        self.closed = False
        self.publish = publish
        self.on_error = on_error
        self.available = asyncio.Event()

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(self.executor, self.backend.open)
        except BaseException:
            with suppress(Exception):
                await loop.run_in_executor(self.executor, self.backend.close)
            self.executor.shutdown(wait=True)
            self.closed = True
            raise
        self.task = asyncio.create_task(self._work())

    def submit(self, item: object) -> None:
        self.submit_many((item,))

    def submit_many(self, items: Collection[object]) -> None:
        if self.closed:
            raise RuntimeError("batch writer is closed")
        self._raise_error()
        if self.queue.qsize() + len(items) > self.queue.maxsize:
            self.rejection = BatchWriterOverloaded(
                "background writer queue is full; measurement is invalid"
            )
            if self.on_error is not None:
                self.on_error(str(self.rejection))
            raise self.rejection
        for item in items:
            self.queue.put_nowait(item)
        if items:
            self.available.set()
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
        loop = asyncio.get_running_loop()
        while True:
            first = await self.queue.get()
            batch = [first]
            deadline = loop.time() + 0.1
            timer = loop.call_at(deadline, self.available.set)
            while len(batch) < self.batch_size:
                try:
                    item = self.queue.get_nowait()
                except asyncio.QueueEmpty:
                    if loop.time() >= deadline:
                        break
                    self.available.clear()
                    await self.available.wait()
                    continue
                batch.append(item)
            timer.cancel()
            first = item = None
            try:
                if self.error is None:
                    result = await loop.run_in_executor(
                        self.executor, self.backend.write_batch, batch
                    )
                    if self.publish is not None and result is not None:
                        await self.publish(result)
            except BaseException as exc:
                self.error = exc
                if self.on_error is not None:
                    self.on_error(f"background writer failed: {type(exc).__name__}")
            finally:
                for _ in batch:
                    self.queue.task_done()
                batch.clear()
                result = None

    def _raise_error(self) -> None:
        if self.error is not None:
            raise self.error
        if self.rejection is not None:
            raise self.rejection


__all__ = ["AsyncBatchWriter", "BatchBackend", "BatchWriterOverloaded"]
