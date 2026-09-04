from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import json
from typing import Any

import pyarrow as pa

from perf_benchmark.core.models import ContextMode, InputKind, Metadata
from perf_benchmark.pipeline.contracts.loader import SOURCE_ORDER_COLUMN


NORMALIZED_SCHEMA = pa.schema(
    [
        pa.field("source_order", pa.int64(), nullable=False),
        pa.field("session_id", pa.string(), nullable=False),
        pa.field("turn_id", pa.string(), nullable=False),
        pa.field("turn_order_key", pa.int64(), nullable=False),
        pa.field("input_kind", pa.string(), nullable=False),
        pa.field("context_mode", pa.string(), nullable=False),
        pa.field("request_payload_offset", pa.int64(), nullable=False),
        pa.field("request_payload_bytes", pa.int64(), nullable=False),
        pa.field("recorded_response_payload_offset", pa.int64()),
        pa.field("recorded_response_payload_bytes", pa.int64()),
        pa.field("estimated_input_tokens", pa.int32(), nullable=False),
        pa.field("reference_output_tokens", pa.int32()),
        pa.field("requested_output_tokens", pa.int32()),
        pa.field("created_at", pa.timestamp("us", tz="UTC")),
        pa.field("metadata_json", pa.string(), nullable=False),
    ]
)


@dataclass(frozen=True, slots=True)
class TokenTexts:
    texts: tuple[str, ...]
    known_tokens: int = 0


@dataclass(frozen=True, slots=True)
class FixedTokens:
    value: int


TokenValue = int | TokenTexts | FixedTokens


@dataclass(frozen=True, slots=True)
class TurnDraft:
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
    source_order: int | None = None
    source_session_id: str | None = None


class RecordNormalizationError(Exception):
    def __init__(self, source_order: int, error: BaseException) -> None:
        self.source_order = source_order
        self.error = error
        super().__init__(str(error))


class NormalizationPlugin(ABC):
    @property
    def tokenizer_path(self) -> str | None:
        return None

    @abstractmethod
    def normalize_batch(self, batch: pa.RecordBatch) -> Iterable[TurnDraft]:
        raise NotImplementedError


class RecordNormalizationPlugin(NormalizationPlugin):
    """Convenience contract for plugins that independently map source rows."""

    def __init__(self, settings: object) -> None:
        if not isinstance(settings, Mapping):
            raise TypeError("normalization plugin requires parsed settings")
        self.settings = settings

    @property
    def tokenizer_path(self) -> str | None:
        value = self.settings.get("tokenizer_path")
        return str(value) if value is not None else None

    def normalize_batch(self, batch: pa.RecordBatch) -> Iterable[TurnDraft]:
        if SOURCE_ORDER_COLUMN not in batch.schema.names:
            raise TypeError(f"loader output is missing {SOURCE_ORDER_COLUMN}")
        for index in range(batch.num_rows):
            one = batch.slice(index, 1)
            source_order = int(one.column(SOURCE_ORDER_COLUMN)[0].as_py())
            try:
                record = _record(one)
                for draft in self.normalize_record(record, source_order):
                    if not isinstance(draft, TurnDraft):
                        raise TypeError("normalization plugin must yield TurnDraft values")
                    if draft.source_order not in (None, source_order):
                        raise ValueError("TurnDraft source_order does not match source row")
                    yield _dataset_tokens(
                        record,
                        replace(draft, source_order=source_order),
                    )
            except BaseException as exc:
                if isinstance(exc, RecordNormalizationError):
                    raise
                raise RecordNormalizationError(source_order, exc) from exc

    @abstractmethod
    def normalize_record(
        self,
        record: Mapping[str, Any],
        source_order: int,
    ) -> Iterable[TurnDraft]:
        raise NotImplementedError


def parse_record_settings(
    settings: dict[str, Any],
    *,
    plugin: str,
    extra: Iterable[str] = (),
) -> dict[str, Any]:
    allowed = {"tokenizer_path", *extra}
    unknown = sorted(set(settings) - allowed)
    if unknown:
        raise ValueError(
            f"unknown {plugin} normalization settings: " + ", ".join(unknown)
        )
    parsed = dict(settings)
    tokenizer_path = parsed.get("tokenizer_path")
    if tokenizer_path is not None and (
        not isinstance(tokenizer_path, str) or not tokenizer_path
    ):
        raise TypeError("tokenizer_path must be a non-empty path")
    return parsed


def _record(one: pa.RecordBatch) -> dict[str, Any]:
    record: dict[str, Any] = {}
    for name in one.schema.names:
        if name == SOURCE_ORDER_COLUMN:
            continue
        field_type = one.schema.field(name).type
        value = one.column(name)[0].as_py()
        if value is not None and getattr(field_type, "extension_name", None) == "arrow.json":
            value = json.loads(value)
        record[name] = value
    return record


def _dataset_tokens(record: Mapping[str, Any], draft: TurnDraft) -> TurnDraft:
    input_count = _declared_token(record, "prompt_tokens", "input_tokens")
    output_count = _declared_token(record, "completion_tokens", "output_tokens")
    requested = record.get("requested_output_tokens")
    if requested is None:
        requested = draft.requested_output_tokens
    if requested is not None:
        if _token_integer(requested, "requested_output_tokens") <= 0:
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


def token_plan(value: TokenValue, name: str) -> int | TokenTexts:
    if isinstance(value, FixedTokens):
        return _token_integer(value.value, name)
    if isinstance(value, TokenTexts):
        _token_integer(value.known_tokens, name)
        return value
    return _token_integer(value, name)


def resolve_token(plan: int | TokenTexts, lengths: Iterator[int]) -> int:
    if isinstance(plan, int):
        return plan
    return plan.known_tokens + sum(next(lengths) for _ in plan.texts)


def token_texts(*values: str, known_tokens: int = 0) -> TokenTexts:
    if not all(isinstance(value, str) for value in values):
        raise TypeError("tokenizer inputs must be text")
    return TokenTexts(tuple(values), _token_integer(known_tokens, "known token count"))


def fixed_tokens(value: int) -> FixedTokens:
    return FixedTokens(_token_integer(value, "fixed token count"))


def message_tokens(message: Mapping[str, Any], fallback_text: str) -> TokenValue:
    value = message.get("token_count")
    return token_texts(fallback_text) if value is None else _token_integer(
        value, "message token_count"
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


def _token_integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be a non-negative integer")
    if value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


__all__ = [
    "FixedTokens",
    "NORMALIZED_SCHEMA",
    "NormalizationPlugin",
    "RecordNormalizationError",
    "RecordNormalizationPlugin",
    "TokenTexts",
    "TokenValue",
    "TurnDraft",
    "combine_tokens",
    "compact_json_text",
    "fixed_tokens",
    "message_tokens",
    "optional_text",
    "parse_created",
    "parse_record_settings",
    "required_text",
    "resolve_token",
    "token_plan",
    "token_texts",
]
