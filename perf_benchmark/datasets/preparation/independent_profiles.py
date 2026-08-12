from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from perf_benchmark.core.models import (
    AudioInput,
    CompletionInput,
    EmbeddingInput,
    RerankInput,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    MediaLocator,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_result,
    source_values,
)
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCapabilities,
    ProfileDefinition,
)


class IndependentProfileSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _IndependentNormalizer:
    def __init__(
        self,
        normalize: Callable[[ProfileInputBatch, int], CanonicalWorkloadRecord],
    ) -> None:
        self._normalize = normalize

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts={
                source_ref: 1 for source_ref in batch.context.source_references
            },
        )


def _definition(
    name: str,
    input_kind: CanonicalInputKind,
    normalize: Callable[[ProfileInputBatch, int], CanonicalWorkloadRecord],
    *,
    media_kinds: tuple[str, ...] = (),
) -> ProfileDefinition:
    return ProfileDefinition(
        name=name,
        version="2",
        capabilities=ProfileCapabilities(
            input_kinds=(input_kind,),
            unit_kinds=("independent",),
            media_kinds=media_kinds,
        ),
        factory=lambda _settings: _IndependentNormalizer(normalize),
        settings_model=IndependentProfileSettings,
    )


def _completion(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref, row, body = _source(batch, index)
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt:
        raise ValueError(f"{source_ref}: prompt must be non-empty text")
    return _canonical_record(
        batch,
        index,
        row,
        CompletionInput(prompt),
        CanonicalInputKind.COMPLETION,
        requested_output_limit=_optional_non_negative_int(body.get("max_tokens"), source_ref),
    )


def _embedding(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref, row, body = _source(batch, index)
    value = body.get("input")
    if isinstance(value, str) and value:
        texts = (value,)
    elif (
        isinstance(value, list) and value and all(isinstance(item, str) and item for item in value)
    ):
        texts = tuple(value)
    else:
        raise ValueError(f"{source_ref}: embedding input must be text or text list")
    return _canonical_record(
        batch,
        index,
        row,
        EmbeddingInput(texts),
        CanonicalInputKind.EMBEDDING,
    )


def _rerank(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref, row, body = _source(batch, index)
    query = body.get("query")
    documents = body.get("documents")
    if not isinstance(query, str) or not query:
        raise ValueError(f"{source_ref}: rerank query must be non-empty text")
    if (
        not isinstance(documents, list)
        or not documents
        or not all(isinstance(item, str) and item for item in documents)
    ):
        raise ValueError(f"{source_ref}: rerank documents must be a text list")
    return _canonical_record(
        batch,
        index,
        row,
        RerankInput(query, tuple(documents)),
        CanonicalInputKind.RERANK,
    )


def _audio(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref, row, body = _source(batch, index)
    locator = body.get("audio_path")
    if not isinstance(locator, str) or not locator:
        raise ValueError(f"{source_ref}: audio_path must be non-empty text")
    audio_format = body.get("format") or Path(urlsplit(locator).path).suffix.lstrip(".")
    if not isinstance(audio_format, str) or not audio_format:
        raise ValueError(f"{source_ref}: audio format must be non-empty text")
    mime_type = f"audio/{audio_format.lower().lstrip('.')}"
    media = MediaLocator(
        "audio",
        _resolve_media_uri(locator, source_ref),
        mime_type=mime_type,
    )
    return _canonical_record(
        batch,
        index,
        row,
        AudioInput(media),
        CanonicalInputKind.AUDIO,
        requested_output_limit=_optional_non_negative_int(body.get("max_tokens"), source_ref),
    )


def _source(batch: ProfileInputBatch, index: int) -> tuple[str, dict[str, Any], dict[str, Any]]:
    source_ref = batch.context.source_references[index]
    row = source_values(batch, index)
    if not isinstance(row, Mapping):
        raise ValueError(f"{source_ref}: expected an object")
    values = dict(row)
    body = (
        values
        if "request_body" not in values
        else _mapping(values["request_body"], "request_body", source_ref)
    )
    return source_ref, values, body


def _canonical_record(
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
    usage = {} if "usage" not in row else _mapping(row["usage"], "usage", source_ref)
    return CanonicalWorkloadRecord(
        source_request_id=request_id,
        request_projection_id=request_id,
        model_input=model_input,
        input_kind=input_kind,
        source_order=batch.context.source_orders[index],
        user_key=_optional_text(row.get("token_name"), "token_name", source_ref),
        source_created_at=_optional_datetime(row.get("created"), source_ref),
        source_completed_at=_optional_datetime(row.get("completed_at"), source_ref),
        historical_usage=HistoricalTokenUsage(
            _optional_non_negative_int(usage.get("prompt_tokens"), source_ref),
            _optional_non_negative_int(usage.get("completion_tokens"), source_ref),
        ),
        requested_output_limit=requested_output_limit,
    )


def _mapping(value: object, name: str, source_ref: str) -> dict[str, Any]:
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


def _optional_text(value: object, name: str, source_ref: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: {name} must be non-empty text")
    return value


def _optional_non_negative_int(value: object, source_ref: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{source_ref}: expected a non-negative integer")
    return value


def _optional_datetime(value: object, source_ref: str) -> datetime | None:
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


def _resolve_media_uri(uri: str, source_ref: str) -> str:
    if uri.startswith("data:") or urlsplit(uri).scheme or Path(uri).is_absolute():
        return uri
    source_path, separator, row = source_ref.rpartition(":row-")
    if not separator or not row.isdigit():
        return uri
    path = Path(source_path)
    if not path.is_absolute():
        return uri
    return str((path.parent / uri).resolve())


OPENAI_COMPLETIONS_PROFILE = _definition(
    "openai-completions", CanonicalInputKind.COMPLETION, _completion
)
OPENAI_EMBEDDINGS_PROFILE = _definition(
    "openai-embeddings", CanonicalInputKind.EMBEDDING, _embedding
)
OPENAI_RERANK_PROFILE = _definition("openai-rerank", CanonicalInputKind.RERANK, _rerank)
OPENAI_AUDIO_PROFILE = _definition(
    "openai-audio",
    CanonicalInputKind.AUDIO,
    _audio,
    media_kinds=("audio",),
)
INDEPENDENT_PROFILE_DEFINITIONS = (
    OPENAI_COMPLETIONS_PROFILE,
    OPENAI_EMBEDDINGS_PROFILE,
    OPENAI_RERANK_PROFILE,
    OPENAI_AUDIO_PROFILE,
)


__all__ = [
    "INDEPENDENT_PROFILE_DEFINITIONS",
    "OPENAI_AUDIO_PROFILE",
    "OPENAI_COMPLETIONS_PROFILE",
    "OPENAI_EMBEDDINGS_PROFILE",
    "OPENAI_RERANK_PROFILE",
]
