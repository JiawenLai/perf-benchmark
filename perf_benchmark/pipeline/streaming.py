from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from perf_benchmark.core.models import Session, Turn

ArrowBatchStream = AsyncIterator[pa.RecordBatch]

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


def duckdb_connection(config: dict[str, Any]):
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


async def decode_sessions(batches: ArrowBatchStream, trial_id: str) -> AsyncIterator[Session]:
    current_id: str | None = None
    current_order = 0
    turns: list[Turn] = []
    async for batch in batches:
        if not batch.schema.equals(CANONICAL_SCHEMA):
            raise TypeError("selector output does not match canonical Arrow schema")
        for row in batch.to_pylist():
            session_id = str(row["session_id"])
            if current_id is not None and session_id != current_id:
                session = Session(id=current_id, trial_id=trial_id, ordinal=current_order, turns=turns)
                session.link()
                yield session
                turns = []
                current_order += 1
            current_id = session_id
            messages = json.loads(row["messages_json"])
            metadata = json.loads(row["metadata_json"])
            if not isinstance(messages, list) or not isinstance(metadata, dict):
                raise TypeError("canonical messages and metadata must decode to list/object")
            turns.append(Turn(
                id=str(row["turn_id"]), session_id=session_id,
                ordinal=int(row["turn_ordinal"]),
                request_messages=[dict(message) for message in messages],
                reference_output=row["reference_output"],
                estimated_input_tokens=int(row["estimated_input_tokens"]),
                reference_output_tokens=(
                    int(row["reference_output_tokens"])
                    if row["reference_output_tokens"] is not None else None
                ),
                metadata=metadata,
            ))
    if current_id is not None:
        session = Session(id=current_id, trial_id=trial_id, ordinal=current_order, turns=turns)
        session.link()
        yield session


__all__ = [
    "ArrowBatchStream", "CANONICAL_SCHEMA", "decode_sessions",
    "duckdb_connection", "streaming_settings",
]
