from __future__ import annotations

from abc import abstractmethod
from perf_benchmark.pipeline.contracts.stages import NormalizationPlugin

import asyncio
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import json
from typing import Any

import pyarrow as pa

from perf_benchmark.core.lifecycle import (
    NORMALIZATION_BATCH_COMPLETED,
    NORMALIZATION_RECORD_FAILED,
)
from perf_benchmark.core.models import ContextMode, InputKind, Metadata, Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import BlobStore
from perf_benchmark.pipeline.streaming import NORMALIZED_SCHEMA
from perf_benchmark.core.tokenization import ModelTokenizer


@dataclass(frozen=True, slots=True)
class TokenTexts:
    texts: tuple[str, ...]
    known_tokens: int = 0


@dataclass(frozen=True, slots=True)
class FixedTokens:
    value: int


TokenValue = int | TokenTexts | FixedTokens


@dataclass(frozen=True, slots=True)
class Draft:
    session_id: str
    turn_id: str
    turn_order_key: int
    request: object
    estimated_input_tokens: TokenValue
    reference_output_tokens: TokenValue | None
    input_kind: InputKind = "chat"
    context_mode: ContextMode = "snapshot"
    recorded_response: object | None = None
    created_at: datetime | None = None
    metadata: Metadata = field(default_factory=dict)
    requested_output_tokens: int | None = None


class _RecordError(Exception):
    def __init__(self, source_order: int, error: BaseException) -> None:
        self.source_order, self.error = source_order, error
        super().__init__(str(error))


class _TokenizerState:
    def __init__(self, ctx: StageContext) -> None:
        self.ctx = ctx
        self.tokenizer: ModelTokenizer | None = None

    def encode(self, values: list[str]) -> list[int]:
        tokenizer = self.tokenizer
        if tokenizer is None:
            tokenizer = self.tokenizer = ModelTokenizer(
                self.ctx.settings.get("tokenizer_path"),
                base_dir=self.ctx.base_dir,
            )
        return tokenizer.count_batch(values)


class AdapterNormalization(NormalizationPlugin):
    def transform(self, source, run: Run, ctx: StageContext):
        async def generate():
            tokenizer = _TokenizerState(ctx)
            async for batch in source.batches():
                try:
                    rows = await asyncio.to_thread(
                        _prepare_loader_batch,
                        self,
                        batch,
                        ctx.settings,
                        tokenizer,
                        ctx.payloads,
                        run,
                    )
                except _RecordError as exc:
                    await _emit_record_error(exc, ctx)
                    raise exc.error
                if not rows:
                    continue
                output = pa.RecordBatch.from_pylist(rows, schema=NORMALIZED_SCHEMA)
                await ctx.events.emit(
                    NORMALIZATION_BATCH_COMPLETED,
                    stage="normalization",
                    data={"rows": output.num_rows, "metadata_bytes": output.nbytes},
                )
                yield output

        return generate()

    @abstractmethod
    def normalize_record(
        self,
        record: Mapping[str, Any],
        source_order: int,
        settings: Mapping[str, Any],
    ) -> Iterable[Draft]:
        raise NotImplementedError


async def _emit_record_error(error: _RecordError, ctx: StageContext) -> None:
    await ctx.events.emit(
        NORMALIZATION_RECORD_FAILED,
        stage="normalization",
        data={
            "source_order": error.source_order,
            "error": f"{type(error.error).__name__}: {error.error}",
        },
    )


def _prepare_loader_batch(
    adapter,
    batch: pa.RecordBatch,
    settings: Mapping[str, Any],
    tokenizer: _TokenizerState,
    payloads: BlobStore,
    run: Run,
) -> list[dict[str, object]]:
    if SOURCE_ORDER_COLUMN not in batch.schema.names:
        raise TypeError(f"loader output is missing {SOURCE_ORDER_COLUMN}")
    prepared: list[tuple[int, Draft]] = []
    for index in range(batch.num_rows):
        one = batch.slice(index, 1)
        source_order = int(one.column(SOURCE_ORDER_COLUMN)[0].as_py())
        try:
            record: dict[str, Any] = {}
            for name in one.schema.names:
                if name == SOURCE_ORDER_COLUMN:
                    continue
                field_type = one.schema.field(name).type
                value = one.column(name)[0].as_py()
                if (
                    value is not None
                    and getattr(field_type, "extension_name", None) == "arrow.json"
                ):
                    value = json.loads(value)
                record[name] = value
            for draft in adapter.normalize_record(record, source_order, settings):
                _validate_draft(draft)
                prepared.append((source_order, _dataset_tokens(record, draft)))
        except BaseException as exc:
            raise _RecordError(source_order, exc) from exc
    resolved = _resolve_tokens(prepared, tokenizer)
    return [_normalized_row(source_order, draft, run, payloads) for source_order, draft in resolved]


def _validate_draft(draft: Draft) -> None:
    if isinstance(draft.turn_order_key, bool) or not isinstance(draft.turn_order_key, int):
        raise TypeError("turn_order_key must be an integer")
    if draft.turn_order_key < 0:
        raise ValueError("turn_order_key must be non-negative")
    if draft.context_mode == "recorded" and draft.recorded_response is None:
        raise ValueError("recorded context requires a recorded assistant response")


def _dataset_tokens(record: Mapping[str, Any], draft: Draft) -> Draft:
    input_count = _declared_token(record, "prompt_tokens", "input_tokens")
    output_count = _declared_token(record, "completion_tokens", "output_tokens")
    requested = record.get("requested_output_tokens")
    if requested is None:
        requested = draft.requested_output_tokens
    if requested is not None and _token_integer(requested, "requested_output_tokens") <= 0:
        raise ValueError("requested_output_tokens must be positive")
    return replace(
        draft,
        requested_output_tokens=requested,
        metadata={
            **draft.metadata,
            "reference_output_source": (
                "dataset_count"
                if output_count is not None
                else "tokenized_reference"
                if draft.reference_output_tokens is not None
                else "unavailable"
            ),
        },
        estimated_input_tokens=_choose_token(draft.estimated_input_tokens, input_count),
        reference_output_tokens=(
            _choose_token(draft.reference_output_tokens, output_count)
            if draft.reference_output_tokens is not None
            else output_count
        ),
    )


def _choose_token(fallback: TokenValue, declared: int | None) -> TokenValue:
    if isinstance(fallback, FixedTokens):
        return fallback.value
    return fallback if declared is None else declared


def _declared_token(
    record: Mapping[str, Any],
    usage_name: str,
    top_level_name: str,
) -> int | None:
    usage = record.get("usage")
    if usage is not None:
        if not isinstance(usage, Mapping):
            raise TypeError("usage must be an object")
        value = usage.get(usage_name)
        if value is not None:
            return _token_integer(value, f"usage.{usage_name}")
    value = record.get(top_level_name)
    return _token_integer(value, top_level_name) if value is not None else None


def _resolve_tokens(
    prepared: list[tuple[int, Draft]],
    tokenizer: _TokenizerState,
) -> list[tuple[int, Draft]]:
    texts: list[str] = []
    plans = []
    for _, draft in prepared:
        input_plan = _token_plan(draft.estimated_input_tokens, "input token count")
        output_plan = (
            _token_plan(draft.reference_output_tokens, "output token count")
            if draft.reference_output_tokens is not None
            else None
        )
        plans.append((input_plan, output_plan))
        for plan in (input_plan, output_plan):
            if isinstance(plan, TokenTexts):
                texts.extend(plan.texts)
    lengths: Iterator[int] = iter(tokenizer.encode(texts) if texts else ())
    resolved: list[tuple[int, Draft]] = []
    for (source_order, draft), (input_plan, output_plan) in zip(prepared, plans, strict=True):
        resolved.append(
            (
                source_order,
                replace(
                    draft,
                    estimated_input_tokens=_resolve_token(input_plan, lengths),
                    reference_output_tokens=(
                        _resolve_token(output_plan, lengths) if output_plan is not None else None
                    ),
                ),
            )
        )
    return resolved


def _token_plan(value: TokenValue, name: str) -> int | TokenTexts:
    if isinstance(value, FixedTokens):
        return _token_integer(value.value, name)
    if isinstance(value, TokenTexts):
        _token_integer(value.known_tokens, name)
        return value
    return _token_integer(value, name)


def _resolve_token(plan: int | TokenTexts, lengths: Iterator[int]) -> int:
    if isinstance(plan, int):
        return plan
    return plan.known_tokens + sum(next(lengths) for _ in plan.texts)


def _normalized_row(
    source_order: int,
    draft: Draft,
    run: Run,
    payloads: BlobStore,
) -> dict[str, object]:
    request_ref = payloads.append(_json_bytes(draft.request))
    response_ref = (
        payloads.append(_json_bytes(draft.recorded_response))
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
        "turn_order_key": draft.turn_order_key,
        "input_kind": draft.input_kind,
        "context_mode": draft.context_mode,
        "request_payload_offset": request_ref.offset,
        "request_payload_bytes": request_ref.byte_length,
        "recorded_response_payload_offset": response_ref.offset if response_ref else None,
        "recorded_response_payload_bytes": response_ref.byte_length if response_ref else None,
        "estimated_input_tokens": draft.estimated_input_tokens,
        "reference_output_tokens": draft.reference_output_tokens,
        "requested_output_tokens": draft.requested_output_tokens,
        "created_at": draft.created_at,
        "metadata_json": json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
    }


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def token_texts(*values: str, known_tokens: int = 0) -> TokenTexts:
    if not all(isinstance(value, str) for value in values):
        raise TypeError("tokenizer inputs must be text")
    return TokenTexts(tuple(values), _token_integer(known_tokens, "known token count"))


def fixed_tokens(value: int) -> FixedTokens:
    return FixedTokens(_token_integer(value, "fixed token count"))


def message_tokens(message: Mapping[str, Any], fallback_text: str) -> TokenValue:
    value = message.get("token_count")
    return (
        token_texts(fallback_text)
        if value is None
        else _token_integer(value, "message token_count")
    )


def combine_tokens(*values: TokenValue) -> TokenValue:
    known, texts = 0, []
    for value in values:
        if isinstance(value, FixedTokens):
            known += value.value
        elif isinstance(value, TokenTexts):
            known += value.known_tokens
            texts.extend(value.texts)
        else:
            known += _token_integer(value, "token count")
    return TokenTexts(tuple(texts), known) if texts else known


def compact_json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _token_integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be a non-negative integer")
    if value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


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
    "combine_tokens",
    "compact_json_text",
    "fixed_tokens",
    "message_tokens",
    "optional_text",
    "parse_created",
    "required_text",
    "setting_bool",
    "token_texts",
]
