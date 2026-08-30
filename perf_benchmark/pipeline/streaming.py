from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, TypeVar

import duckdb
import pyarrow as pa

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import RunContext

ArrowBatchStream = AsyncIterator[pa.RecordBatch]
T = TypeVar("T")

CANONICAL_SCHEMA = pa.schema([
    pa.field("source_order", pa.int64(), nullable=False),
    pa.field("session_id", pa.string(), nullable=False),
    pa.field("turn_id", pa.string(), nullable=False),
    pa.field("turn_ordinal", pa.int32(), nullable=False),
    pa.field("messages_json", pa.string(), nullable=False),
    pa.field("reference_output", pa.string()),
    pa.field("estimated_input_tokens", pa.int32(), nullable=False),
    pa.field("reference_output_tokens", pa.int32()),
    pa.field("created_at", pa.timestamp("us", tz="UTC")),
    pa.field("metadata_json", pa.string(), nullable=False),
])


def streaming_settings(config: dict[str, Any]) -> tuple[int, str, Path | None]:
    value = config.get("streaming", {})
    if not isinstance(value, dict):
        raise TypeError("streaming must be an object")
    rows = int(value.get("batch_rows", 1024))
    memory = str(value.get("memory_limit", "512MB")).upper()
    if rows <= 0:
        raise ValueError("streaming.batch_rows must be positive")
    if not re.fullmatch(r"[1-9][0-9]*(KB|MB|GB)", memory):
        raise ValueError("streaming.memory_limit must use KB, MB or GB")
    temporary = value.get("temp_directory")
    return rows, memory, Path(str(temporary)).expanduser() if temporary else None


def duckdb_connection(config: dict[str, Any]) -> duckdb.DuckDBPyConnection:
    _, memory, temporary = streaming_settings(config)
    connection = duckdb.connect()
    connection.execute(f"SET memory_limit = '{memory}'")
    connection.execute("SET threads = 1")
    connection.execute("SET preserve_insertion_order = true")
    if temporary is not None:
        temporary.mkdir(parents=True, exist_ok=True)
        escaped = str(temporary).replace("'", "''")
        connection.execute(f"SET temp_directory = '{escaped}'")
    return connection


class _ReplayBackend:
    def __init__(self, config: dict[str, Any], batch_rows: int) -> None:
        self.config = config
        self.batch_rows = batch_rows
        self.db: duckdb.DuckDBPyConnection
        self.reader: pa.RecordBatchReader

    def open(self) -> None:
        self.db = duckdb_connection(self.config)
        self.db.execute("""
            CREATE TABLE canonical(
              source_order BIGINT NOT NULL,
              session_id VARCHAR NOT NULL,
              turn_id VARCHAR NOT NULL,
              turn_ordinal INTEGER NOT NULL,
              messages_json VARCHAR NOT NULL,
              reference_output VARCHAR,
              estimated_input_tokens INTEGER NOT NULL,
              reference_output_tokens INTEGER,
              created_at TIMESTAMPTZ,
              metadata_json VARCHAR NOT NULL
            )
        """)

    def append(self, batch: pa.RecordBatch) -> None:
        if not batch.schema.equals(CANONICAL_SCHEMA):
            raise TypeError("selector output does not match canonical Arrow schema")
        self.db.register("_canonical_batch", batch)
        try:
            self.db.execute("INSERT INTO canonical SELECT * FROM _canonical_batch")
        finally:
            self.db.unregister("_canonical_batch")

    def open_cursor(self) -> None:
        self.reader = self.db.execute(
            "SELECT * FROM canonical "
            "ORDER BY source_order, session_id, turn_ordinal"
        ).to_arrow_reader(batch_size=self.batch_rows)

    def next_batch(self) -> pa.RecordBatch | None:
        try:
            return self.reader.read_next_batch().cast(CANONICAL_SCHEMA)
        except StopIteration:
            return None

    def close_cursor(self) -> None:
        self.reader.close()

    def close(self) -> None:
        self.db.close()


class _ReplayStore:
    def __init__(self, config: dict[str, Any]) -> None:
        batch_rows, _, _ = streaming_settings(config)
        self.backend = _ReplayBackend(config, batch_rows)
        self.executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="benchmark-replay",
        )
        self.closed = False

    async def start(self) -> None:
        await self._call(self.backend.open)

    async def append(self, batch: pa.RecordBatch) -> None:
        await self._call(self.backend.append, batch)

    async def batches(self) -> ArrowBatchStream:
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

    async def _call(
        self,
        function: Callable[..., T],
        *args: object,
    ) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self.executor,
            lambda: function(*args),
        )


async def decode_sessions(
    batches: ArrowBatchStream,
    trial: Trial,
) -> AsyncIterator[Session]:
    current_source_id: str | None = None
    current_order = 0
    turns: list[Turn] = []
    seen: set[str] = set()

    def build_session(source_id: str, values: list[Turn]) -> Session:
        session = Session(
            id=f"{trial.id}:session-{current_order}",
            trial_id=trial.id,
            ordinal=current_order,
            turns=values,
            metadata={"source_session_id": source_id},
        )
        session.link()
        return session

    async for batch in batches:
        if not batch.schema.equals(CANONICAL_SCHEMA):
            raise TypeError("replay data does not match canonical Arrow schema")
        for row in batch.to_pylist():
            source_session_id = str(row["session_id"])
            if (
                current_source_id is not None
                and source_session_id != current_source_id
            ):
                seen.add(current_source_id)
                if source_session_id in seen:
                    raise ValueError(
                        f"session_id is not contiguous: {source_session_id}"
                    )
                yield build_session(current_source_id, turns)
                turns = []
                current_order += 1
            current_source_id = source_session_id
            ordinal = int(row["turn_ordinal"])
            if turns and ordinal <= turns[-1].ordinal:
                raise ValueError(
                    "turn ordinal is not strictly increasing in session "
                    f"{source_session_id}"
                )
            messages = json.loads(row["messages_json"])
            metadata = json.loads(row["metadata_json"])
            if not isinstance(messages, list) or not isinstance(metadata, dict):
                raise TypeError(
                    "canonical messages and metadata must decode to list/object"
                )
            source_turn_id = str(row["turn_id"])
            turns.append(Turn(
                id=f"{trial.id}:turn-{current_order}-{ordinal}",
                ordinal=ordinal,
                request_messages=[dict(message) for message in messages],
                reference_output=row["reference_output"],
                estimated_input_tokens=int(row["estimated_input_tokens"]),
                reference_output_tokens=(
                    int(row["reference_output_tokens"])
                    if row["reference_output_tokens"] is not None
                    else None
                ),
                metadata={
                    **metadata,
                    "source_session_id": source_session_id,
                    "source_turn_id": source_turn_id,
                },
            ))
    if current_source_id is not None:
        yield build_session(current_source_id, turns)


class StreamingInput:
    def __init__(self, replay: _ReplayStore) -> None:
        self.replay = replay
        self.closed = False

    @classmethod
    async def open(
        cls,
        run: Run,
        ctx: RunContext,
        lifecycle,
        loader,
        normalizer,
        selector,
    ) -> StreamingInput:
        source = None
        streams: list[ArrowBatchStream] = []
        replay = _ReplayStore(ctx.config)
        await replay.start()
        try:
            await lifecycle.start("loader")
            source = await loader.open(run, ctx.stage("loader"))
            raw = source.batches()
            streams.append(raw)
            await lifecycle.start("normalization")
            normalized = normalizer.transform(
                raw, run, ctx.stage("normalization")
            )
            streams.append(normalized)
            await lifecycle.start("selector")
            selected = selector.select(
                normalized, run, ctx.stage("selector")
            )
            streams.append(selected)
            cancelled = False
            async for batch in selected:
                if ctx.cancellation.is_cancelled():
                    cancelled = True
                    break
                await replay.append(batch)
            if cancelled:
                await lifecycle.cancel_open()
            else:
                await lifecycle.complete_open()
            return cls(replay)
        except BaseException as exc:
            await lifecycle.fail_open(
                exc,
                stages=("loader", "normalization", "selector"),
            )
            await replay.close()
            raise
        finally:
            for stream in reversed(streams):
                close = getattr(stream, "aclose", None)
                if close is not None:
                    try:
                        await close()
                    except BaseException:
                        pass
            if source is not None:
                await source.close()

    def sessions(self, trial: Trial) -> AsyncIterator[Session]:
        return decode_sessions(self.replay.batches(), trial)

    async def close(self) -> None:
        if not self.closed:
            await self.replay.close()
            self.closed = True


__all__ = [
    "ArrowBatchStream",
    "CANONICAL_SCHEMA",
    "StreamingInput",
    "decode_sessions",
    "duckdb_connection",
    "streaming_settings",
]
