from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from typing import Any

import pyarrow as pa

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark.datasets.preparation import CanonicalWorkloadRecord


_DYNAMIC_VALUE_TYPE = pa.list_(
    pa.struct(
        [
            pa.field("path", pa.list_(pa.string()), nullable=False),
            pa.field("kind", pa.string(), nullable=False),
            pa.field("string_value", pa.large_string()),
            pa.field("integer_value", pa.int64()),
            pa.field("float_value", pa.float64()),
            pa.field("boolean_value", pa.bool_()),
        ]
    )
)

_MODEL_INPUT_TYPE = pa.struct(
    [
        pa.field("kind", pa.string(), nullable=False),
        pa.field(
            "chat_messages",
            pa.list_(
                pa.struct(
                    [
                        pa.field("role", pa.string(), nullable=False),
                        pa.field("content", _DYNAMIC_VALUE_TYPE, nullable=False),
                        pa.field("extra", _DYNAMIC_VALUE_TYPE, nullable=False),
                    ]
                )
            ),
        ),
        pa.field("tools", _DYNAMIC_VALUE_TYPE),
        pa.field("tool_choice", _DYNAMIC_VALUE_TYPE),
        pa.field("completion_prompt", pa.large_string()),
        pa.field("embedding_texts", pa.list_(pa.string())),
        pa.field("rerank_query", pa.large_string()),
        pa.field("rerank_documents", pa.list_(pa.string())),
        pa.field("audio_media", _DYNAMIC_VALUE_TYPE),
    ]
)

CANONICAL_SCHEMA = pa.schema(
    (
        pa.field("source_request_id", pa.string(), nullable=False),
        pa.field("source_order", pa.int64(), nullable=False),
        pa.field("input_kind", pa.string(), nullable=False),
        pa.field("user_key", pa.string()),
        pa.field("conversation_key", pa.string()),
        pa.field("request_projection_id", pa.string()),
        pa.field("session_key", pa.string()),
        pa.field("turn_ordinal", pa.int64()),
        pa.field("source_created_at", pa.timestamp("us", tz="UTC")),
        pa.field("source_completed_at", pa.timestamp("us", tz="UTC")),
        pa.field("historical_prompt_tokens", pa.int64()),
        pa.field("historical_completion_tokens", pa.int64()),
        pa.field("prepared_input_token_count", pa.int64()),
        pa.field("requested_output_limit", pa.int64()),
        pa.field("generated_session", pa.bool_(), nullable=False),
        pa.field("model_input", _MODEL_INPUT_TYPE, nullable=False),
        pa.field("historical_response", _DYNAMIC_VALUE_TYPE, nullable=False),
        pa.field("tool_calls", _DYNAMIC_VALUE_TYPE, nullable=False),
        pa.field("metadata", _DYNAMIC_VALUE_TYPE, nullable=False),
    )
)


def canonical_record_batch(records: Iterable[CanonicalWorkloadRecord]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(
        [canonical_record_row(record) for record in records],
        schema=CANONICAL_SCHEMA,
    )


def canonical_records(batch: pa.RecordBatch) -> Iterator[CanonicalWorkloadRecord]:
    if not isinstance(batch, pa.RecordBatch):
        raise TypeError("canonical output must be an Arrow RecordBatch")
    if not batch.schema.equals(CANONICAL_SCHEMA, check_metadata=True):
        raise ValueError("Profile output does not match the canonical Arrow schema")
    for index in range(batch.num_rows):
        yield canonical_record(batch, index)


def canonical_record(batch: pa.RecordBatch, index: int) -> CanonicalWorkloadRecord:
    from perf_benchmark.datasets.preparation import record_from_obj

    def value(name: str):
        return batch.column(name)[index].as_py()

    return record_from_obj(
        {
            "source_request_id": value("source_request_id"),
            "source_order": value("source_order"),
            "input_kind": value("input_kind"),
            "user_key": value("user_key"),
            "conversation_key": value("conversation_key"),
            "request_projection_id": value("request_projection_id"),
            "session_key": value("session_key"),
            "turn_ordinal": value("turn_ordinal"),
            "source_created_at": _datetime_obj(value("source_created_at")),
            "source_completed_at": _datetime_obj(value("source_completed_at")),
            "historical_usage": {
                "prompt_tokens": value("historical_prompt_tokens"),
                "completion_tokens": value("historical_completion_tokens"),
            },
            "prepared_input_token_count": value("prepared_input_token_count"),
            "requested_output_limit": value("requested_output_limit"),
            "generated_session": value("generated_session"),
            "model_input": _model_input_obj(value("model_input")),
            "historical_response": _dynamic_obj(value("historical_response")),
            "tool_calls": _dynamic_obj(value("tool_calls")),
            "metadata": _dynamic_obj(value("metadata")),
        }
    )


def canonical_record_row(record: CanonicalWorkloadRecord) -> Mapping[str, Any]:
    from perf_benchmark.datasets.preparation import record_to_obj

    value = record_to_obj(record)
    usage = record.historical_usage
    return {
        "source_request_id": record.source_request_id,
        "source_order": record.source_order,
        "input_kind": record.input_kind.value,
        "user_key": record.user_key,
        "conversation_key": record.conversation_key,
        "request_projection_id": record.request_projection_id,
        "session_key": record.session_key,
        "turn_ordinal": record.turn_ordinal,
        "source_created_at": record.source_created_at,
        "source_completed_at": record.source_completed_at,
        "historical_prompt_tokens": usage.prompt_tokens,
        "historical_completion_tokens": usage.completion_tokens,
        "prepared_input_token_count": record.prepared_input_token_count,
        "requested_output_limit": record.requested_output_limit,
        "generated_session": record.generated_session,
        "model_input": _model_input_value(record.model_input),
        "historical_response": _dynamic_value(value["historical_response"]),
        "tool_calls": _dynamic_value(value["tool_calls"]),
        "metadata": _dynamic_value(value["metadata"]),
    }


def _dynamic_value(value: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def append(path: tuple[str, ...], kind: str, **values: Any) -> None:
        row = {
            "path": list(path),
            "kind": kind,
            "string_value": None,
            "integer_value": None,
            "float_value": None,
            "boolean_value": None,
        }
        row.update(values)
        rows.append(row)

    def walk(current: Any, path: tuple[str, ...]) -> None:
        if isinstance(current, Mapping):
            append(path, "map")
            for key, item in current.items():
                walk(item, (*path, str(key)))
            return
        if isinstance(current, (list, tuple)):
            append(path, "list")
            for index, item in enumerate(current):
                walk(item, (*path, str(index)))
            return
        if current is None:
            append(path, "null")
        elif isinstance(current, bool):
            append(path, "boolean", boolean_value=current)
        elif isinstance(current, int):
            if -(2**63) <= current < 2**63:
                append(path, "integer", integer_value=current)
            else:
                append(path, "big-integer", string_value=str(current))
        elif isinstance(current, float):
            append(path, "float", float_value=current)
        elif isinstance(current, str):
            append(path, "string", string_value=current)
        else:
            raise TypeError(f"unsupported canonical dynamic value: {type(current)!r}")

    walk(value, ())
    return rows


def _dynamic_obj(rows: Sequence[Mapping[str, Any]]) -> Any:
    def value(row: Mapping[str, Any]) -> Any:
        kind = row["kind"]
        if kind == "map":
            return {}
        if kind == "list":
            return []
        if kind == "null":
            return None
        if kind == "boolean":
            return bool(row["boolean_value"])
        if kind == "integer":
            return int(row["integer_value"])
        if kind == "big-integer":
            return int(row["string_value"])
        if kind == "float":
            return float(row["float_value"])
        if kind == "string":
            return str(row["string_value"])
        raise ValueError(f"unsupported canonical dynamic kind: {kind!r}")

    root: Any = None
    for row in sorted(rows, key=lambda item: len(item["path"])):
        path = tuple(str(item) for item in row["path"])
        decoded = value(row)
        if not path:
            root = decoded
            continue
        parent = root
        for component in path[:-1]:
            parent = parent[int(component)] if isinstance(parent, list) else parent[component]
        component = path[-1]
        if isinstance(parent, list):
            index = int(component)
            if index != len(parent):
                raise ValueError("canonical dynamic list paths are not contiguous")
            parent.append(decoded)
        else:
            parent[component] = decoded
    return root


def _model_input_value(model_input) -> Mapping[str, Any]:
    from perf_benchmark.datasets.preparation import _input_to_obj

    value = _input_to_obj(model_input)
    kind = value["kind"]
    result = {
        "kind": kind,
        "chat_messages": None,
        "tools": None,
        "tool_choice": None,
        "completion_prompt": None,
        "embedding_texts": None,
        "rerank_query": None,
        "rerank_documents": None,
        "audio_media": None,
    }
    if kind == "chat":
        result["chat_messages"] = [
            {
                "role": item["role"],
                "content": _dynamic_value(item["content"]),
                "extra": _dynamic_value(item["extra"]),
            }
            for item in value["messages"]
        ]
        result["tools"] = _dynamic_value(value["tools"])
        result["tool_choice"] = _dynamic_value(value["tool_choice"])
    elif kind == "completion":
        result["completion_prompt"] = value["prompt"]
    elif kind == "embedding":
        result["embedding_texts"] = list(value["texts"])
    elif kind == "rerank":
        result["rerank_query"] = value["query"]
        result["rerank_documents"] = list(value["documents"])
    elif kind == "audio":
        result["audio_media"] = _dynamic_value(value["media"])
    return result


def _model_input_obj(value: Mapping[str, Any]) -> Mapping[str, Any]:
    kind = value["kind"]
    if kind == "chat":
        return {
            "kind": kind,
            "messages": [
                {
                    "role": item["role"],
                    "content": _dynamic_obj(item["content"]),
                    "extra": _dynamic_obj(item["extra"]),
                }
                for item in value["chat_messages"]
            ],
            "tools": _dynamic_obj(value["tools"]),
            "tool_choice": _dynamic_obj(value["tool_choice"]),
        }
    if kind == "completion":
        return {"kind": kind, "prompt": value["completion_prompt"]}
    if kind == "embedding":
        return {"kind": kind, "texts": value["embedding_texts"]}
    if kind == "rerank":
        return {
            "kind": kind,
            "query": value["rerank_query"],
            "documents": value["rerank_documents"],
        }
    if kind == "audio":
        return {"kind": kind, "media": _dynamic_obj(value["audio_media"])}
    raise ValueError(f"unsupported canonical input kind: {kind!r}")


def _datetime_obj(value: datetime | None) -> Any:
    return None if value is None else {
        "_canonical_type": "datetime",
        "value": value.isoformat(),
    }


__all__ = [
    "CANONICAL_SCHEMA",
    "canonical_record",
    "canonical_record_batch",
    "canonical_record_row",
    "canonical_records",
]
