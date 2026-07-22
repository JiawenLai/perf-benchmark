from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from perf_benchmark.core.models import EmbeddingInput, NormalizedRequest, RerankInput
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


def _mapping(value: object) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return dict(parsed) if isinstance(parsed, Mapping) else None
    return None


def _time(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    raise ValueError(f"unsupported timestamp: {value!r}")


def _integer(value: object) -> int | None:
    return None if value is None else int(value)


def _text(value: object) -> str | None:
    return None if value in (None, "") else str(value)


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()[:24]
