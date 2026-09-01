from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, TypeVar, cast

import duckdb
import pyarrow as pa

from perf_benchmark.core.models import ContextMode, InputKind, Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.datasets import BatchPolicy
from perf_benchmark.pipeline.payloads import PayloadRef

ArrowBatchStream = AsyncIterator[pa.RecordBatch]
T = TypeVar("T")

CANONICAL_SCHEMA = pa.schema([
    pa.field("source_order", pa.int64(), nullable=False),
    pa.field("session_id", pa.string(), nullable=False),
    pa.field("turn_id", pa.string(), nullable=False),
    pa.field("turn_ordinal", pa.int32(), nullable=False),
    pa.field("input_kind", pa.string(), nullable=False),
    pa.field("context_mode", pa.string(), nullable=False),
    pa.field("request_payload_ref", pa.string(), nullable=False),
    pa.field("request_payload_bytes", pa.int64(), nullable=False),
    pa.field("recorded_response_payload_ref", pa.string()),
    pa.field("recorded_response_payload_bytes", pa.int64()),
    pa.field("estimated_input_tokens", pa.int32(), nullable=False),
    pa.field("reference_output_tokens", pa.int32()),
    pa.field("created_at", pa.timestamp("us", tz="UTC")),
    pa.field("metadata_json", pa.string(), nullable=False),
])


def streaming_settings(config: dict[str, Any]) -> tuple[int, str, Path | None]:
    value = config.get("streaming", {})
    if not isinstance(value, dict):
        raise TypeError("streaming must be an object")
    rows = int(value.get("reader_batch_rows", 128))
    memory = str(value.get("memory_limit", "512MB")).upper()
    if rows <= 0:
        raise ValueError("streaming.reader_batch_rows must be positive")
    if not re.fullmatch(r"[1-9][0-9]*(KB|MB|GB)", memory):
        raise ValueError("streaming.memory_limit must use KB, MB or GB")
    temporary = value.get("temp_directory")
    return rows, memory, Path(str(temporary)).expanduser() if temporary else None


def _byte_size(value: object, name: str) -> int:
    if isinstance(value, int):
        size = value
    else:
        match = re.fullmatch(r"([1-9][0-9]*)(KIB|MIB|GIB)", str(value).upper())
        if match is None:
            raise ValueError(f"streaming.{name} must use KiB, MiB or GiB")
        scale = {"KIB": 1024, "MIB": 1024**2, "GIB": 1024**3}[match.group(2)]
        size = int(match.group(1)) * scale
    if size <= 0:
        raise ValueError(f"streaming.{name} must be positive")
    return size


def batch_policy(config: dict[str, Any]) -> BatchPolicy:
    value = config.get("streaming", {})
    rows, _, _ = streaming_settings(config)
    target = _byte_size(value.get("target_batch_bytes", "16MiB"), "target_batch_bytes")
    maximum = _byte_size(value.get("max_batch_bytes", "64MiB"), "max_batch_bytes")
    prefetch = int(value.get("prefetch_batches", 1))
    if maximum < target:
        raise ValueError("streaming.max_batch_bytes must not be smaller than target_batch_bytes")
    if prefetch <= 0:
        raise ValueError("streaming.prefetch_batches must be positive")
    return BatchPolicy(rows, target, maximum, prefetch)


def duckdb_connection(
    config: dict[str, Any],
    database: str = ":memory:",
) -> duckdb.DuckDBPyConnection:
    _, memory, temporary = streaming_settings(config)
    connection = duckdb.connect(database)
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
              input_kind VARCHAR NOT NULL,
              context_mode VARCHAR NOT NULL,
              request_payload_ref VARCHAR NOT NULL,
              request_payload_bytes BIGINT NOT NULL,
              recorded_response_payload_ref VARCHAR,
              recorded_response_payload_bytes BIGINT,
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
            "WITH ordered AS ("
            " SELECT canonical.*, min(source_order) OVER "
            " (PARTITION BY session_id) AS session_order"
            " FROM canonical"
            ") SELECT * EXCLUDE(session_order) FROM ordered "
            "ORDER BY session_order, session_id, turn_ordinal, source_order"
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
        metadata_source_id = values[0].metadata.get(
            "source_session_id", source_id
        )
        session = Session(
            id=f"{trial.id}:session-{current_order}",
            trial_id=trial.id,
            ordinal=current_order,
            turns=values,
            metadata={"source_session_id": metadata_source_id},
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
            metadata = json.loads(row["metadata_json"])
            if not isinstance(metadata, dict):
                raise TypeError("canonical metadata must decode to an object")
            input_kind = str(row["input_kind"])
            if input_kind not in {"chat", "embedding", "rerank"}:
                raise ValueError(f"unsupported canonical input_kind: {input_kind}")
            context_mode = str(row["context_mode"])
            if context_mode not in {"snapshot", "recorded", "live"}:
                raise ValueError(
                    f"unsupported canonical context_mode: {context_mode}"
                )
            response_ref_value = row["recorded_response_payload_ref"]
            response_ref_bytes = row["recorded_response_payload_bytes"]
            if (response_ref_value is None) != (response_ref_bytes is None):
                raise ValueError("recorded response payload ref is incomplete")
            if context_mode == "recorded" and response_ref_value is None:
                raise ValueError("recorded Turn requires an assistant response payload")
            source_turn_id = str(row["turn_id"])
            turns.append(Turn(
                id=f"{trial.id}:turn-{current_order}-{ordinal}",
                ordinal=ordinal,
                input_kind=cast(InputKind, input_kind),
                context_mode=cast(ContextMode, context_mode),
                request_payload_ref=PayloadRef(
                    str(row["request_payload_ref"]),
                    int(row["request_payload_bytes"]),
                ),
                recorded_response_payload_ref=(
                    PayloadRef(
                        str(row["recorded_response_payload_ref"]),
                        int(row["recorded_response_payload_bytes"]),
                    )
                    if response_ref_value is not None
                    else None
                ),
                estimated_input_tokens=int(row["estimated_input_tokens"]),
                reference_output_tokens=(
                    int(row["reference_output_tokens"])
                    if row["reference_output_tokens"] is not None
                    else None
                ),
                metadata={
                    "source_session_id": source_session_id,
                    "source_turn_id": source_turn_id,
                    **metadata,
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
            await lifecycle.start("normalization")
            normalized = normalizer.transform(
                source, run, ctx.stage("normalization")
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
    "batch_policy",
    "decode_sessions",
    "duckdb_connection",
    "streaming_settings",
]
