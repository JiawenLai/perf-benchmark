from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.core.models import EmbeddingInput, NormalizedRequest, RerankInput
from perf_benchmark.datasets.adapters.common import (
    as_mapping as _mapping,
    optional_int as _integer,
    optional_text as _text,
    parse_time as _time,
    stable_id as _stable_id,
)
from perf_benchmark.datasets.io.readers import RawRecord


class OpenAIEmbeddingsNormalizer:
    name = "openai-embeddings"
    version = "1"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        row, body = _row_and_body(raw)
        value = body.get("input", row.get("input"))
        if isinstance(value, str):
            texts = (value,)
        elif isinstance(value, list) and value and all(isinstance(item, str) for item in value):
            texts = tuple(value)
        else:
            raise ValueError(f"{raw.source_ref}: embedding input must be text or text list")
        return _normalized(raw, row, EmbeddingInput(texts))


class OpenAIRerankNormalizer:
    name = "openai-rerank"
    version = "1"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        row, body = _row_and_body(raw)
        query = body.get("query", row.get("query"))
        documents = body.get("documents", row.get("documents"))
        if not isinstance(query, str) or not query:
            raise ValueError(f"{raw.source_ref}: rerank query must be non-empty text")
        if (
            not isinstance(documents, list)
            or not documents
            or not all(isinstance(item, str) for item in documents)
        ):
            raise ValueError(f"{raw.source_ref}: rerank documents must be a text list")
        return _normalized(raw, row, RerankInput(query, tuple(documents)))


def _row_and_body(raw: RawRecord) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(raw.value, Mapping):
        raise ValueError(f"{raw.source_ref}: expected an object")
    row = dict(raw.value)
    body = _mapping(row.get("request_body")) or row
    return row, body


def _normalized(raw: RawRecord, row: dict[str, Any], model_input) -> NormalizedRequest:
    usage = _mapping(row.get("usage")) or {}
    return NormalizedRequest(
        source_request_id=str(row.get("id") or _stable_id(raw.source_ref)),
        input=model_input,
        user_key=_text(row.get("token_name") or row.get("user_id")),
        conversation_key=None,
        created_at=_time(row.get("created") or row.get("created_at")),
        completed_at=_time(row.get("completed_at")),
        stable_sequence=_integer(row.get("sequence")),
        expected_input_tokens=_integer(usage.get("prompt_tokens")),
        expected_output_tokens=None,
        metadata={"source_ref": raw.source_ref},
    )
