from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pyarrow as pa
from tokenizers import Tokenizer

from perf_benchmark.core.lifecycle import (
    NORMALIZATION_BATCH_COMPLETED,
    NORMALIZATION_RECORD_FAILED,
)
from perf_benchmark.core.models import ContextMode, InputKind, Metadata, Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import CHUNK_BYTES
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA, streaming_settings
from perf_benchmark.plugins.normalization.tokenizer import load_tokenizer


@dataclass(frozen=True, slots=True)
class Draft:
    session_id: str
    turn_id: str
    ordinal: int
    request: object
    estimated_input_tokens: int
    reference_output_tokens: int | None
    input_kind: InputKind = "chat"
    context_mode: ContextMode = "snapshot"
    recorded_response: object | None = None
    created_at: datetime | None = None
    metadata: Metadata = field(default_factory=dict)


class AdapterNormalization:
    requires_tokenizer = True

    def transform(self, source, run: Run, ctx: StageContext):
        tokenizer = load_tokenizer(ctx) if self.requires_tokenizer else None

        async def generate():
            rows: list[dict[str, object]] = []
            batch_rows, _, _ = streaming_settings(ctx.run.config)
            async for row in self.canonical_rows(source, run, ctx, tokenizer):
                rows.append(row)
                if len(rows) >= batch_rows:
                    yield await _emit(rows, ctx)
                    rows = []
            if rows:
                yield await _emit(rows, ctx)

        return generate()

    async def canonical_rows(
        self,
        source,
        run: Run,
        ctx: StageContext,
        tokenizer: Tokenizer | None,
    ) -> AsyncIterator[dict[str, object]]:
        async for batch in source.batches():
            if SOURCE_ORDER_COLUMN not in batch.schema.names:
                raise TypeError(f"loader output is missing {SOURCE_ORDER_COLUMN}")
            order_column = batch.column(batch.schema.get_field_index(SOURCE_ORDER_COLUMN))
            for index in range(batch.num_rows):
                source_order = int(order_column[index].as_py())
                try:
                    record = {
                        name: batch.column(batch.schema.get_field_index(name))[index].as_py()
                        for name in batch.schema.names
                        if name != SOURCE_ORDER_COLUMN
                    }
                    for draft in self.normalize_record(
                        record, source_order, tokenizer, ctx.settings
                    ):
                        yield await _canonical_row(draft, source_order, run, ctx)
                except Exception as exc:
                    await ctx.run.events.emit(
                        NORMALIZATION_RECORD_FAILED,
                        stage="normalization",
                        data={
                            "source_order": source_order,
                            "error": f"{type(exc).__name__}: {exc}",
                        },
                    )
                    raise

    def normalize_record(
        self,
        record: Mapping[str, Any],
        source_order: int,
        tokenizer: Tokenizer | None,
        settings: Mapping[str, Any],
    ) -> Iterable[Draft]:
        raise NotImplementedError


async def _canonical_row(
    draft: Draft,
    source_order: int,
    run: Run,
    ctx: StageContext,
) -> dict[str, object]:
    if draft.ordinal < 0:
        raise ValueError("turn ordinal must be non-negative")
    if draft.context_mode == "recorded" and draft.recorded_response is None:
        raise ValueError("recorded context requires a recorded assistant response")
    request_ref = await ctx.run.payloads.append(json_chunks(draft.request))
    response_ref = (
        await ctx.run.payloads.append(json_chunks(draft.recorded_response))
        if draft.recorded_response is not None
        else None
    )
    metadata = {
        "source_order": source_order,
        "source_session_id": draft.session_id,
        "source_turn_id": draft.turn_id,
        **draft.metadata,
    }
    return {
        "source_order": source_order,
        "session_id": f"{run.id}:{draft.session_id}",
        "turn_id": f"{run.id}:{draft.turn_id}",
        "turn_ordinal": draft.ordinal,
        "input_kind": draft.input_kind,
        "context_mode": draft.context_mode,
        "request_payload_ref": request_ref.value,
        "request_payload_bytes": request_ref.byte_length,
        "recorded_response_payload_ref": (
            response_ref.value if response_ref is not None else None
        ),
        "recorded_response_payload_bytes": (
            response_ref.byte_length if response_ref is not None else None
        ),
        "estimated_input_tokens": draft.estimated_input_tokens,
        "reference_output_tokens": draft.reference_output_tokens,
        "created_at": draft.created_at,
        "metadata_json": json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
    }


async def _emit(rows: list[dict[str, object]], ctx: StageContext) -> pa.RecordBatch:
    output = pa.RecordBatch.from_pylist(rows, schema=CANONICAL_SCHEMA)
    await ctx.run.events.emit(
        NORMALIZATION_BATCH_COMPLETED,
        stage="normalization",
        data={"rows": output.num_rows, "metadata_bytes": output.nbytes},
    )
    return output


async def json_chunks(value: object):
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
    for text in encoder.iterencode(value):
        data = text.encode("utf-8")
        for start in range(0, len(data), CHUNK_BYTES):
            yield data[start:start + CHUNK_BYTES]


def required_text(record: Mapping[str, Any], name: str) -> str:
    value = record.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be non-empty text")
    return value


def optional_text(record: Mapping[str, Any], name: str) -> str | None:
    value = record.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    return value or None


def tokens(tokenizer: Tokenizer | None, *values: str) -> int:
    if tokenizer is None:
        raise RuntimeError("normalization tokenizer is unavailable")
    return sum(
        len(tokenizer.encode(value, add_special_tokens=False).ids)
        for value in values
    )


def parse_created(value: object) -> datetime:
    if isinstance(value, bool):
        raise TypeError("created must be an epoch timestamp or ISO-8601 text")
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("created must include a timezone")
        return parsed.astimezone(timezone.utc)
    raise TypeError("created must be an epoch timestamp or ISO-8601 text")


def setting_bool(settings: Mapping[str, Any], name: str) -> bool:
    value = settings.get(name, False)
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be boolean")
    return value


__all__ = [
    "AdapterNormalization",
    "Draft",
    "json_chunks",
    "optional_text",
    "parse_created",
    "required_text",
    "setting_bool",
    "tokens",
]
