from __future__ import annotations

from collections.abc import Callable, Iterable

import orjson
import pyarrow as pa

from perf_benchmark.core.models import NormalizedRequest, RequestTemplate
RAW_SCHEMA = pa.schema(
    (
        pa.field("source_ref", pa.string(), nullable=False),
        pa.field("raw_json", pa.string(), nullable=False),
    )
)

NORMALIZED_SCHEMA = pa.schema(
    (
        pa.field("source_ref", pa.string(), nullable=False),
        pa.field("source_request_id", pa.string(), nullable=False),
        pa.field("user_key", pa.string()),
        pa.field("conversation_key", pa.string()),
        pa.field("created_ns", pa.int64()),
        pa.field("completed_ns", pa.int64()),
        pa.field("stable_sequence", pa.int64()),
        pa.field("input_tokens", pa.int64()),
        pa.field("output_tokens", pa.int64()),
        pa.field("request_json", pa.string(), nullable=False),
        pa.field("metadata_json", pa.string(), nullable=False),
    )
)


def raw_json_batch(source_refs: list[str], values: list[str]) -> pa.RecordBatch:
    return pa.RecordBatch.from_arrays(
        [pa.array(source_refs), pa.array(values)],
        schema=RAW_SCHEMA,
    )


def normalized_batch(
    rows: Iterable[tuple[str, NormalizedRequest]],
) -> pa.RecordBatch:
    from perf_benchmark.datasets.pipeline.serde import (
        datetime_to_ns,
        mapping_to_json,
        request_to_json,
    )

    columns: list[list[object]] = [[] for _ in NORMALIZED_SCHEMA]
    for source_ref, value in rows:
        request = RequestTemplate(
            source_request_id=value.source_request_id,
            input=value.input,
            expected_input_tokens=value.expected_input_tokens,
            max_output_tokens=value.expected_output_tokens,
            historical_created_at=value.created_at,
            historical_completed_at=value.completed_at,
            metadata=value.metadata,
        )
        values = (
            source_ref,
            value.source_request_id,
            value.user_key,
            value.conversation_key,
            datetime_to_ns(value.created_at),
            datetime_to_ns(value.completed_at),
            value.stable_sequence,
            value.expected_input_tokens,
            value.expected_output_tokens,
            request_to_json(request),
            mapping_to_json(value.metadata),
        )
        for column, item in zip(columns, values):
            column.append(item)
    return pa.RecordBatch.from_arrays(
        [pa.array(column, type=field.type) for column, field in zip(columns, NORMALIZED_SCHEMA)],
        schema=NORMALIZED_SCHEMA,
    )


def normalize_raw_json_batch(
    batch: pa.RecordBatch,
    normalize_value: Callable[[object, str], NormalizedRequest],
) -> pa.RecordBatch:
    source_refs = batch.column("source_ref")
    raw_json = batch.column("raw_json")
    return normalized_batch(
        (
            source_refs[index].as_py(),
            normalize_value(
                orjson.loads(raw_json[index].as_py()),
                source_refs[index].as_py(),
            ),
        )
        for index in range(batch.num_rows)
    )


def normalized_values_batch(rows: Iterable[tuple[object, ...]]) -> pa.RecordBatch:
    columns: list[list[object]] = [[] for _ in NORMALIZED_SCHEMA]
    for row in rows:
        if len(row) != len(columns):
            raise ValueError("normalized row does not match the canonical Arrow schema")
        for column, value in zip(columns, row):
            column.append(value)
    return pa.RecordBatch.from_arrays(
        [
            pa.array(column, type=field.type)
            for column, field in zip(columns, NORMALIZED_SCHEMA)
        ],
        schema=NORMALIZED_SCHEMA,
    )
