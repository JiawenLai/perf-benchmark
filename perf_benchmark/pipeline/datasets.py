from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from queue import Full
import threading

import janus
import pyarrow as pa

from perf_benchmark.core.lifecycle import LOADER_BATCH_LOADED
from perf_benchmark.pipeline.context import StageContext

SOURCE_ORDER_COLUMN = "__pb_source_order"
_END = object()


@dataclass(frozen=True, slots=True)
class BatchPolicy:
    reader_batch_rows: int
    target_batch_bytes: int
    max_batch_bytes: int
    prefetch_batches: int


@dataclass(frozen=True, slots=True)
class _Failure:
    error: BaseException


class PreparedDatasetSource:
    """Iterate one prepared HF Dataset on a worker thread with bounded prefetch."""

    def __init__(self, dataset, policy: BatchPolicy, ctx: StageContext) -> None:
        self._dataset = dataset.with_format("arrow")
        self._policy = policy
        self._ctx = ctx
        self._raw_schema = dataset.features.arrow_schema
        if SOURCE_ORDER_COLUMN in self._raw_schema.names:
            raise ValueError(f"loader data contains reserved column {SOURCE_ORDER_COLUMN}")
        self._queue: janus.Queue | None = None
        self._producer: asyncio.Task[None] | None = None
        self._stop = threading.Event()
        self._consumed = False
        self._closed = False

    @property
    def schema(self) -> pa.Schema:
        return self._raw_schema.append(pa.field(SOURCE_ORDER_COLUMN, pa.int64(), False))

    async def batches(self):
        if self._consumed:
            raise RuntimeError("dataset source can only be consumed once")
        self._consumed = True
        self._queue = janus.Queue(maxsize=self._policy.prefetch_batches)
        self._producer = asyncio.create_task(asyncio.to_thread(self._produce))
        batch_index = 0
        try:
            while True:
                item = await self._queue.async_q.get()
                if item is _END:
                    break
                if isinstance(item, _Failure):
                    raise item.error
                if not isinstance(item, pa.RecordBatch):
                    raise TypeError("dataset producer returned an invalid item")
                if item.num_rows == 1 and item.nbytes > self._policy.max_batch_bytes:
                    await self._ctx.run.events.emit(
                        "loader.record.oversized",
                        stage="loader",
                        data={
                            "source_order": item.column(SOURCE_ORDER_COLUMN)[0].as_py(),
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
                        "source_kind": "hf-datasets",
                    },
                )
                batch_index += 1
                yield item
            await self._producer
        finally:
            self._stop.set()

    async def close(self) -> None:
        if self._closed:
            return
        self._stop.set()
        if self._producer is not None:
            await self._producer
        if self._queue is not None:
            self._queue.close()
            await self._queue.wait_closed()
        self._closed = True

    def _produce(self) -> None:
        assert self._queue is not None
        order = 0
        try:
            for value in self._dataset.iter(batch_size=self._policy.reader_batch_rows):
                if self._stop.is_set():
                    return
                if not isinstance(value, pa.Table):
                    raise TypeError("Hugging Face dataset did not produce an Arrow table")
                for batch in value.to_batches(max_chunksize=self._policy.reader_batch_rows):
                    if not batch.schema.equals(self._raw_schema, check_metadata=False):
                        raise TypeError("dataset batches do not have one Arrow schema")
                    orders = pa.array(range(order, order + batch.num_rows), type=pa.int64())
                    order += batch.num_rows
                    ordered = batch.append_column(SOURCE_ORDER_COLUMN, orders)
                    for part in split_record_batch(ordered, self._policy):
                        if not self._put(part):
                            return
        except BaseException as exc:
            if not self._put(_Failure(exc)):
                return
        self._put(_END)

    def _put(self, item: object) -> bool:
        assert self._queue is not None
        while not self._stop.is_set():
            try:
                self._queue.sync_q.put(item, timeout=0.1)
                return True
            except Full:
                pass
        return False


def split_record_batch(batch: pa.RecordBatch, policy: BatchPolicy):
    pending = [batch]
    while pending:
        value = pending.pop()
        if value.num_rows <= 1 or value.nbytes <= policy.target_batch_bytes:
            yield value
            continue
        midpoint = value.num_rows // 2
        pending.append(value.slice(midpoint))
        pending.append(value.slice(0, midpoint))


def resolve_local_files(
    value: str | list[str] | tuple[str, ...],
    *,
    base_dir: Path,
    suffixes: frozenset[str],
) -> tuple[Path, ...]:
    requested = (value,) if isinstance(value, str) else tuple(value)
    files: list[Path] = []
    for item in requested:
        if not isinstance(item, str) or not item:
            raise TypeError("data_files must contain paths")
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = base_dir / path
        path = path.resolve()
        if path.is_dir():
            files.extend(
                candidate for candidate in sorted(path.iterdir())
                if candidate.is_file() and candidate.suffix.lower() in suffixes
            )
        elif path.is_file() and path.suffix.lower() in suffixes:
            files.append(path)
        else:
            raise ValueError(f"unsupported or missing dataset path: {path}")
    if not files:
        raise ValueError("dataset contains no supported files")
    return tuple(files)


__all__ = [
    "BatchPolicy",
    "PreparedDatasetSource",
    "SOURCE_ORDER_COLUMN",
    "resolve_local_files",
    "split_record_batch",
]
