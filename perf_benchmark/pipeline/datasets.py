from __future__ import annotations

import asyncio
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pyarrow as pa

from perf_benchmark.core.lifecycle import LOADER_BATCH_LOADED
from perf_benchmark.pipeline.context import StageContext

SOURCE_ORDER_COLUMN = "__pb_source_order"


@dataclass(frozen=True, slots=True)
class BatchPolicy:
    reader_batch_rows: int
    target_batch_bytes: int
    max_batch_bytes: int
    prefetch_batches: int


class SyncBatchBackend(Protocol):
    def open(self) -> pa.Schema: ...
    def next_batch(self) -> pa.Table | pa.RecordBatch | None: ...
    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class _Failure:
    error: BaseException


_END = object()


class ThreadedDatasetSource:
    """Run one synchronous reader on one thread behind bounded backpressure."""

    def __init__(
        self,
        backend: SyncBatchBackend,
        policy: BatchPolicy,
        ctx: StageContext,
        *,
        source_kind: str,
    ) -> None:
        self._backend = backend
        self._policy = policy
        self._ctx = ctx
        self._source_kind = source_kind
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="benchmark-dataset",
        )
        self._schema: pa.Schema | None = None
        self._queue: asyncio.Queue[pa.RecordBatch | _Failure | object] | None = None
        self._producer: asyncio.Task[None] | None = None
        self._consumed = False
        self._closed = False
        self._next_source_order = 0

    @property
    def schema(self) -> pa.Schema:
        if self._schema is None:
            raise RuntimeError("dataset source is not open")
        return self._schema

    async def start(self) -> None:
        raw_schema = await self._call(self._backend.open)
        if SOURCE_ORDER_COLUMN in raw_schema.names:
            raise ValueError(f"loader data contains reserved column {SOURCE_ORDER_COLUMN}")
        self._schema = raw_schema.append(pa.field(SOURCE_ORDER_COLUMN, pa.int64(), False))

    async def batches(self):
        if self._consumed:
            raise RuntimeError("dataset source can only be consumed once")
        self._consumed = True
        self._queue = asyncio.Queue(maxsize=self._policy.prefetch_batches)
        self._producer = asyncio.create_task(self._produce())
        batch_index = 0
        try:
            while True:
                item = await self._queue.get()
                if item is _END:
                    break
                if isinstance(item, _Failure):
                    raise item.error
                if not isinstance(item, pa.RecordBatch):
                    raise TypeError("dataset producer returned an invalid item")
                if item.num_rows == 1 and item.nbytes > self._policy.max_batch_bytes:
                    order_index = item.schema.get_field_index(SOURCE_ORDER_COLUMN)
                    await self._ctx.run.events.emit(
                        "loader.record.oversized",
                        stage="loader",
                        data={
                            "source_order": int(item.column(order_index)[0].as_py()),
                            "bytes": item.nbytes,
                            "max_batch_bytes": self._policy.max_batch_bytes,
                        },
                    )
                await self._ctx.run.events.emit(
                    LOADER_BATCH_LOADED,
                    stage="loader",
                    data={
                        "batch_index": batch_index,
                        "rows": item.num_rows,
                        "source_bytes": item.nbytes,
                        "source_kind": self._source_kind,
                    },
                )
                batch_index += 1
                yield item
            await self._producer
        finally:
            if self._producer is not None and not self._producer.done():
                self._producer.cancel()
                try:
                    await self._producer
                except asyncio.CancelledError:
                    pass

    async def close(self) -> None:
        if self._closed:
            return
        if self._producer is not None and not self._producer.done():
            self._producer.cancel()
            try:
                await self._producer
            except asyncio.CancelledError:
                pass
        await self._call(self._backend.close)
        self._executor.shutdown(wait=True, cancel_futures=True)
        self._closed = True

    async def _produce(self) -> None:
        assert self._queue is not None
        try:
            while True:
                value = await self._call(self._backend.next_batch)
                if value is None:
                    break
                for batch in self._normalize(value):
                    await self._queue.put(batch)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            await self._queue.put(_Failure(exc))
        finally:
            await self._queue.put(_END)

    def _normalize(self, value: pa.Table | pa.RecordBatch) -> Iterator[pa.RecordBatch]:
        raw_schema = self.schema.remove(self.schema.get_field_index(SOURCE_ORDER_COLUMN))
        batches = (
            value.to_batches(max_chunksize=self._policy.reader_batch_rows)
            if isinstance(value, pa.Table)
            else (value,)
        )
        for batch in batches:
            if batch.num_rows == 0:
                continue
            if not batch.schema.equals(raw_schema, check_metadata=False):
                raise TypeError("loader files do not have one consistent Arrow schema")
            orders = pa.array(
                range(self._next_source_order, self._next_source_order + batch.num_rows),
                type=pa.int64(),
            )
            self._next_source_order += batch.num_rows
            ordered = batch.append_column(SOURCE_ORDER_COLUMN, orders)
            yield from split_record_batch(ordered, self._policy)

    async def _call(self, function, *args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, lambda: function(*args))


def split_record_batch(
    batch: pa.RecordBatch,
    policy: BatchPolicy,
) -> Iterator[pa.RecordBatch]:
    if batch.num_rows <= 1 or batch.nbytes <= policy.target_batch_bytes:
        yield batch
        return
    rows = max(
        1,
        min(
            batch.num_rows,
            int(batch.num_rows * policy.target_batch_bytes / batch.nbytes),
        ),
    )
    offset = 0
    while offset < batch.num_rows:
        part = batch.slice(offset, min(rows, batch.num_rows - offset))
        if part.nbytes > policy.max_batch_bytes and part.num_rows > 1:
            yield from split_record_batch(part, policy)
        else:
            yield part
        offset += part.num_rows


def resolve_local_files(
    values: str | Sequence[str],
    *,
    base_dir: Path,
    suffixes: frozenset[str],
) -> tuple[Path, ...]:
    requested = (values,) if isinstance(values, str) else tuple(values)
    if not requested:
        raise ValueError("source files are required")
    files: list[Path] = []
    for value in requested:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = base_dir / path
        if path.is_dir():
            selected = sorted(
                candidate for candidate in path.iterdir()
                if candidate.is_file() and candidate.suffix.lower() in suffixes
            )
            if not selected:
                raise ValueError("source directory has no supported files")
            files.extend(selected)
        elif path.is_file():
            if path.suffix.lower() not in suffixes:
                raise ValueError("source file extension is not supported")
            files.append(path)
        else:
            raise ValueError("source file does not exist")
    if len({path.suffix.lower() for path in files}) > 1:
        raise ValueError("mixed-format source directories are not supported")
    return tuple(files)


__all__ = [
    "BatchPolicy",
    "SOURCE_ORDER_COLUMN",
    "SyncBatchBackend",
    "ThreadedDatasetSource",
    "resolve_local_files",
    "split_record_batch",
]
