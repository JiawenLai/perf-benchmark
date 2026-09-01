from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, TimeoutError as FutureTimeout
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging
import math
import os
from pathlib import Path
import threading
from typing import Protocol

import pyarrow as pa

from perf_benchmark.core.lifecycle import LOADER_BATCH_LOADED
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.dataset_cache import (
    CacheLease,
    DatasetCache,
    dataset_cache_settings,
)

SOURCE_ORDER_COLUMN = "__pb_source_order"
logger = logging.getLogger("perf_benchmark.pipeline.datasets")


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
class LocalDatasetPlan:
    source_kind: str
    files: tuple[Path, ...]
    identity: dict[str, object]
    infer_schema: Callable[[], pa.Schema]
    open_shard: Callable[[tuple[Path, ...], pa.Schema, int], SyncBatchBackend]
    implementation_revision: int = 1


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


class LocalDatasetSource:
    """Cache and concurrently stream one ordered local dataset."""

    def __init__(
        self,
        plan: LocalDatasetPlan,
        policy: BatchPolicy,
        ctx: StageContext,
        cache: DatasetCache,
        lease: CacheLease,
        raw_schema: pa.Schema,
        workers: int,
        worker_memory_bytes: int,
        temporary_root: Path | None,
    ) -> None:
        self._plan = plan
        self._policy = policy
        self._ctx = ctx
        self._cache = cache
        self._lease = lease
        self._raw_schema = raw_schema
        self._workers = workers
        self._worker_memory_bytes = worker_memory_bytes
        self._temporary_root = temporary_root
        self._executor = ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="benchmark-dataset",
        )
        self._futures: list[asyncio.Future[None]] = []
        self._queue: asyncio.Queue[pa.RecordBatch | _Failure | object] | None = None
        self._stop = threading.Event()
        self._consumed = False
        self._closed = False
        self._completed = False
        self._next_source_order = 0
        self._batch_index = 0
        self._consumer_active = threading.Event()

    @classmethod
    async def open(
        cls,
        plan: LocalDatasetPlan,
        ctx: StageContext,
        *,
        cache: DatasetCache | None = None,
    ) -> LocalDatasetSource:
        from perf_benchmark.pipeline.streaming import (
            batch_policy,
            streaming_settings,
        )

        policy = batch_policy(ctx.run.config)
        _, memory, temporary_root = streaming_settings(ctx.run.config)
        cache_settings = dataset_cache_settings(
            ctx.run.config,
            base_dir=ctx.base_dir,
        )
        memory_bytes = _memory_bytes(memory)
        workers = max(1, min(
            4,
            len(plan.files),
            max(1, memory_bytes // policy.max_batch_bytes),
        ))
        cache = cache or DatasetCache(
            cache_settings.root,
            max_bytes=cache_settings.max_bytes,
        )
        key = cache.key(
            source_kind=plan.source_kind,
            identity=plan.identity,
            implementation_revision=plan.implementation_revision,
            reader_batch_rows=policy.reader_batch_rows,
            files=plan.files,
        )
        loop = asyncio.get_running_loop()
        acquire_future = loop.run_in_executor(
            None,
            lambda: cache.acquire(
                key,
                enabled=cache_settings.enabled,
                temporary_root=temporary_root,
            ),
        )
        try:
            lease = await asyncio.shield(acquire_future)
        except asyncio.CancelledError:
            lease = await acquire_future
            await loop.run_in_executor(None, lease.close)
            raise
        try:
            if lease.hit:
                raw_schema = await loop.run_in_executor(
                    None, lambda: _ipc_schema(lease.parts)
                )
                workers = 1
                logger.info("loader cache hit source_kind=%s", plan.source_kind)
            else:
                raw_schema = await loop.run_in_executor(None, plan.infer_schema)
                logger.info(
                    "loader cache %s source_kind=%s workers=%d",
                    "miss" if lease.enabled else "disabled",
                    plan.source_kind,
                    workers,
                )
            if SOURCE_ORDER_COLUMN in raw_schema.names:
                raise ValueError(
                    f"loader data contains reserved column {SOURCE_ORDER_COLUMN}"
                )
            return cls(
                plan,
                policy,
                ctx,
                cache,
                lease,
                raw_schema,
                workers,
                memory_bytes // workers,
                temporary_root,
            )
        except BaseException:
            await loop.run_in_executor(None, lease.close)
            raise

    @property
    def schema(self) -> pa.Schema:
        return self._raw_schema.append(
            pa.field(SOURCE_ORDER_COLUMN, pa.int64(), False)
        )

    async def batches(self):
        if self._consumed:
            raise RuntimeError("dataset source can only be consumed once")
        self._consumed = True
        try:
            if self._lease.hit:
                async for batch in self._cached_batches(self._lease.parts):
                    yield batch
            else:
                self._consumer_active.set()
                self._start_workers()
                assert self._queue is not None
                while True:
                    item = await self._queue.get()
                    if item is _END:
                        break
                    if isinstance(item, _Failure):
                        raise item.error
                    if not isinstance(item, pa.RecordBatch):
                        raise TypeError("dataset producer returned an invalid item")
                    async for batch in self._emit(item):
                        yield batch
                await self._futures[0]
                for index, future in enumerate(self._futures[1:], 1):
                    await future
                    async for batch in self._cached_batches((self._part(index),)):
                        yield batch
                loop = asyncio.get_running_loop()
                published = await loop.run_in_executor(None, self._lease.publish)
                if published:
                    logger.info("loader cache published source_kind=%s", self._plan.source_kind)
            self._completed = True
        finally:
            self._consumer_active.clear()
            if not self._completed:
                self._stop.set()

    async def close(self) -> None:
        if self._closed:
            return
        self._stop.set()
        if self._futures:
            await asyncio.gather(*self._futures, return_exceptions=True)
        self._executor.shutdown(wait=True, cancel_futures=True)
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._lease.close)
        self._closed = True

    def _start_workers(self) -> None:
        loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=self._policy.prefetch_batches)
        shards = _contiguous_shards(self._plan.files, self._workers)
        self._futures = [
            loop.run_in_executor(
                self._executor,
                self._build_shard,
                index,
                shard,
                loop,
            )
            for index, shard in enumerate(shards)
        ]

    def _build_shard(
        self,
        index: int,
        files: tuple[Path, ...],
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        backend = self._plan.open_shard(
            files,
            self._raw_schema,
            self._worker_memory_bytes,
        )
        try:
            schema = backend.open()
            if not schema.equals(self._raw_schema, check_metadata=False):
                raise TypeError("loader files do not have one consistent Arrow schema")
            part = self._part(index)
            options = pa.ipc.IpcWriteOptions(compression="zstd")
            with part.open("wb") as stream, pa.ipc.new_file(
                stream,
                self._raw_schema,
                options=options,
            ) as writer:
                while not self._stop.is_set():
                    value = backend.next_batch()
                    if value is None:
                        break
                    for batch in _raw_batches(
                        value,
                        self._raw_schema,
                        self._policy.reader_batch_rows,
                    ):
                        writer.write_batch(batch)
                        if index == 0 and not self._put_from_thread(loop, batch):
                            return
            os.chmod(part, 0o600)
        except BaseException as exc:
            self._stop.set()
            if index == 0:
                self._put_from_thread(loop, _Failure(exc), force=True)
            raise
        finally:
            backend.close()
            if index == 0:
                self._put_from_thread(loop, _END, force=True)

    def _put_from_thread(
        self,
        loop: asyncio.AbstractEventLoop,
        item: pa.RecordBatch | _Failure | object,
        *,
        force: bool = False,
    ) -> bool:
        assert self._queue is not None
        future: Future[None] = asyncio.run_coroutine_threadsafe(
            self._queue.put(item),
            loop,
        )
        while True:
            try:
                future.result(timeout=0.1)
                return True
            except FutureTimeout:
                if self._stop.is_set() and (
                    not force or not self._consumer_active.is_set()
                ):
                    future.cancel()
                    return False

    async def _cached_batches(self, parts: tuple[Path, ...]):
        loop = asyncio.get_running_loop()
        for part in parts:
            backend = _IPCBackend(part)
            await loop.run_in_executor(self._executor, backend.open)
            try:
                while True:
                    batch = await loop.run_in_executor(
                        self._executor, backend.next_batch
                    )
                    if batch is None:
                        break
                    async for emitted in self._emit(batch):
                        yield emitted
            finally:
                await loop.run_in_executor(self._executor, backend.close)

    async def _emit(self, batch: pa.RecordBatch):
        orders = pa.array(
            range(
                self._next_source_order,
                self._next_source_order + batch.num_rows,
            ),
            type=pa.int64(),
        )
        self._next_source_order += batch.num_rows
        ordered = batch.append_column(SOURCE_ORDER_COLUMN, orders)
        for part in split_record_batch(ordered, self._policy):
            if part.num_rows == 1 and part.nbytes > self._policy.max_batch_bytes:
                order_index = part.schema.get_field_index(SOURCE_ORDER_COLUMN)
                await self._ctx.run.events.emit(
                    "loader.record.oversized",
                    stage="loader",
                    data={
                        "source_order": int(part.column(order_index)[0].as_py()),
                        "bytes": part.nbytes,
                        "max_batch_bytes": self._policy.max_batch_bytes,
                    },
                )
            await self._ctx.run.events.emit(
                LOADER_BATCH_LOADED,
                stage="loader",
                data={
                    "batch_index": self._batch_index,
                    "rows": part.num_rows,
                    "source_bytes": part.nbytes,
                    "source_kind": self._plan.source_kind,
                },
            )
            self._batch_index += 1
            yield part

    def _part(self, index: int) -> Path:
        return self._lease.directory / f"part-{index:05d}.arrow"


class _IPCBackend:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.stream = None
        self.reader = None
        self.index = 0

    def open(self) -> pa.Schema:
        self.stream = self.path.open("rb")
        self.reader = pa.ipc.open_file(self.stream)
        return self.reader.schema

    def next_batch(self) -> pa.RecordBatch | None:
        assert self.reader is not None
        if self.index >= self.reader.num_record_batches:
            return None
        batch = self.reader.get_batch(self.index)
        self.index += 1
        return batch

    def close(self) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        self.reader = None


def _raw_batches(
    value: pa.Table | pa.RecordBatch,
    schema: pa.Schema,
    reader_batch_rows: int,
) -> Iterator[pa.RecordBatch]:
    batches = (
        value.to_batches(max_chunksize=reader_batch_rows)
        if isinstance(value, pa.Table)
        else pa.Table.from_batches([value]).to_batches(max_chunksize=reader_batch_rows)
    )
    for batch in batches:
        if batch.num_rows == 0:
            continue
        if not batch.schema.equals(schema, check_metadata=False):
            raise TypeError("loader files do not have one consistent Arrow schema")
        yield batch


def _contiguous_shards(
    files: tuple[Path, ...],
    workers: int,
) -> tuple[tuple[Path, ...], ...]:
    size = math.ceil(len(files) / workers)
    return tuple(files[index:index + size] for index in range(0, len(files), size))


def _ipc_schema(parts: tuple[Path, ...]) -> pa.Schema:
    if not parts:
        raise ValueError("dataset cache contains no Arrow shards")
    schema: pa.Schema | None = None
    for part in parts:
        with part.open("rb") as stream:
            current = pa.ipc.open_file(stream).schema
        if schema is None:
            schema = current
        elif not current.equals(schema, check_metadata=False):
            raise TypeError("dataset cache shards do not have one schema")
    assert schema is not None
    return schema


def _memory_bytes(value: str) -> int:
    scales = {"KB": 1000, "MB": 1000**2, "GB": 1000**3}
    for suffix, scale in scales.items():
        if value.endswith(suffix):
            return int(value[:-len(suffix)]) * scale
    raise ValueError("streaming.memory_limit must use KB, MB or GB")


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
    "LocalDatasetPlan",
    "LocalDatasetSource",
    "SOURCE_ORDER_COLUMN",
    "SyncBatchBackend",
    "ThreadedDatasetSource",
    "resolve_local_files",
    "split_record_batch",
]
