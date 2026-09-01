from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable, TypeVar

import pyarrow as pa

T = TypeVar("T")


class _ArrowReplayBackend:
    def __init__(self, schema: pa.Schema, temporary: Path | None) -> None:
        self.schema = schema
        self.temporary = temporary
        self.directory: TemporaryDirectory[str] | None = None
        self.sink: pa.NativeFile | None = None
        self.writer = None
        self.source: pa.NativeFile | None = None
        self.reader = None
        self.batch_index = 0
        self.sealed = False
        self.current_session: str | None = None
        self.current_ordinal: int | None = None
        self.completed_sessions: set[str] = set()

    def open(self) -> None:
        if self.temporary is not None:
            self.temporary.mkdir(parents=True, exist_ok=True)
        self.directory = TemporaryDirectory(
            prefix="perf-benchmark-replay-",
            dir=self.temporary,
        )
        path = Path(self.directory.name) / "canonical.arrow"
        self.sink = pa.OSFile(str(path), "wb")
        self.writer = pa.ipc.new_file(self.sink, self.schema)

    def append(self, batch: pa.RecordBatch) -> None:
        if self.sealed:
            raise RuntimeError("replay store is sealed")
        if not batch.schema.equals(self.schema):
            raise TypeError("selector output does not match canonical Arrow schema")
        sessions = batch.column("session_id").to_pylist()
        ordinals = batch.column("turn_ordinal").to_pylist()
        for session_value, ordinal_value in zip(sessions, ordinals, strict=True):
            session = str(session_value)
            ordinal = int(ordinal_value)
            if session == self.current_session:
                if self.current_ordinal is not None and ordinal <= self.current_ordinal:
                    raise ValueError(
                        "turn ordinal is not strictly increasing in session "
                        f"{session}"
                    )
            else:
                if self.current_session is not None:
                    self.completed_sessions.add(self.current_session)
                if session in self.completed_sessions:
                    raise ValueError(f"session_id is not contiguous: {session}")
                self.current_session = session
            self.current_ordinal = ordinal
        self.writer.write_batch(batch)

    def seal(self) -> None:
        if self.sealed:
            return
        self.writer.close()
        self.writer = None
        self.sink.close()
        self.sink = None
        self.sealed = True

    def open_cursor(self) -> None:
        if not self.sealed or self.directory is None:
            raise RuntimeError("replay store is not sealed")
        path = Path(self.directory.name) / "canonical.arrow"
        self.source = pa.memory_map(str(path), "r")
        self.reader = pa.ipc.RecordBatchFileReader(self.source)
        self.batch_index = 0

    def next_batch(self) -> pa.RecordBatch | None:
        if self.batch_index >= self.reader.num_record_batches:
            return None
        batch = self.reader.get_batch(self.batch_index)
        self.batch_index += 1
        return batch

    def close_cursor(self) -> None:
        self.reader = None
        if self.source is not None:
            self.source.close()
            self.source = None

    def close(self) -> None:
        self.close_cursor()
        if self.writer is not None:
            self.writer.close()
            self.writer = None
        if self.sink is not None:
            self.sink.close()
            self.sink = None
        if self.directory is not None:
            self.directory.cleanup()
            self.directory = None


class ReplayStore:
    def __init__(self, schema: pa.Schema, temporary: Path | None) -> None:
        self.backend = _ArrowReplayBackend(schema, temporary)
        self.executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="benchmark-replay",
        )
        self.closed = False

    async def start(self) -> None:
        await self._call(self.backend.open)

    async def append(self, batch: pa.RecordBatch) -> None:
        await self._call(self.backend.append, batch)

    async def seal(self) -> None:
        await self._call(self.backend.seal)

    async def batches(self):
        await self._call(self.backend.open_cursor)
        try:
            while True:
                batch = await self._call(self.backend.next_batch)
                if batch is None:
                    break
                yield batch
        finally:
            await self._call(self.backend.close_cursor)

    async def close(self) -> None:
        if self.closed:
            return
        await self._call(self.backend.close)
        self.executor.shutdown(wait=True)
        self.closed = True

    async def _call(self, function: Callable[..., T], *args: object) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self.executor,
            lambda: function(*args),
        )


__all__ = ["ReplayStore"]
