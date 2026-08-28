"""Chassis helpers for independent-input Dataset Plugins."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    source_values,
)


def source_row(
    batch: ProfileInputBatch, index: int
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    source_ref = batch.context.source_references[index]
    row = source_values(batch, index)
    if not isinstance(row, Mapping):
        raise ValueError(f"{source_ref}: expected an object")
    values = dict(row)
    body = (
        values
        if "request_body" not in values
        else mapping(values["request_body"], "request_body", source_ref)
    )
    return source_ref, values, body


def canonical_record(
    batch: ProfileInputBatch,
    index: int,
    row: Mapping[str, Any],
    model_input: object,
    input_kind: CanonicalInputKind,
    *,
    requested_output_limit: int | None = None,
) -> CanonicalWorkloadRecord:
    source_ref = batch.context.source_references[index]
    request_id = row.get("id")
    if request_id is None:
        request_id = hashlib.sha256(source_ref.encode()).hexdigest()
    elif not isinstance(request_id, str) or not request_id:
        raise ValueError(f"{source_ref}: id must be non-empty text")
    usage = {} if "usage" not in row else mapping(row["usage"], "usage", source_ref)
    return CanonicalWorkloadRecord(
        source_request_id=request_id,
        request_projection_id=request_id,
        model_input=model_input,
        input_kind=input_kind,
        source_order=batch.context.source_orders[index],
        user_key=optional_text(row.get("token_name"), "token_name", source_ref),
        source_created_at=optional_datetime(row.get("created"), source_ref),
        source_completed_at=optional_datetime(row.get("completed_at"), source_ref),
        historical_usage=HistoricalTokenUsage(
            optional_non_negative_int(usage.get("prompt_tokens"), source_ref),
            optional_non_negative_int(usage.get("completion_tokens"), source_ref),
        ),
        requested_output_limit=requested_output_limit,
    )


def mapping(value: object, name: str, source_ref: str) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError as error:
            raise ValueError(f"{source_ref}: {name} must be an object") from error
        if isinstance(decoded, Mapping):
            return dict(decoded)
    raise ValueError(f"{source_ref}: {name} must be an object")


def optional_text(value: object, name: str, source_ref: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: {name} must be non-empty text")
    return value


def optional_non_negative_int(value: object, source_ref: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{source_ref}: expected a non-negative integer")
    return value


def optional_datetime(value: object, source_ref: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: timestamp must be ISO-8601 text")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{source_ref}: invalid ISO-8601 timestamp") from error


def resolve_media_uri(uri: str, source_ref: str) -> str:
    if uri.startswith("data:") or urlsplit(uri).scheme or Path(uri).is_absolute():
        return uri
    source_path, separator, row = source_ref.rpartition(":row-")
    if not separator or not row.isdigit():
        return uri
    path = Path(source_path)
    if not path.is_absolute():
        return uri
    return str((path.parent / uri).resolve())


__all__ = [
    "canonical_record",
    "mapping",
    "optional_datetime",
    "optional_non_negative_int",
    "optional_text",
    "resolve_media_uri",
    "source_row",
]
