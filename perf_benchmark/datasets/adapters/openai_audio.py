from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from perf_benchmark.core.models import AudioInput, MediaReference, NormalizedRequest
from perf_benchmark.datasets.adapters.common import (
    optional_int as _integer,
    optional_text as _text,
    parse_time as _time,
    stable_id as _id,
)
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.batches import normalize_raw_json_batch


class OpenAIAudioNormalizer:
    name = "openai-audio"
    version = "1"

    def normalize_batch(self, batch):
        return normalize_raw_json_batch(batch, self._normalize)

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        return self._normalize(raw.value, raw.source_ref)

    def _normalize(self, value: object, source_ref: str) -> NormalizedRequest:
        if not isinstance(value, Mapping):
            raise ValueError(f"{source_ref}: expected an object")
        row = dict(value)
        body = row.get("request_body") or row
        if not isinstance(body, Mapping):
            raise ValueError(f"{source_ref}: request body must be an object")
        content_ref = body.get("audio_path") or body.get("content_ref") or body.get("file")
        if not isinstance(content_ref, str) or not content_ref:
            raise ValueError(f"{source_ref}: missing audio file reference")
        audio_format = body.get("format") or Path(content_ref).suffix.lstrip(".")
        if not isinstance(audio_format, str) or not audio_format:
            raise ValueError(f"{source_ref}: missing audio format")
        usage = row.get("usage") if isinstance(row.get("usage"), Mapping) else {}
        return NormalizedRequest(
            source_request_id=str(row.get("id") or _id(source_ref)),
            input=AudioInput(
                MediaReference(
                    "audio",
                    content_ref,
                    mime_type=f"audio/{audio_format.lower().lstrip('.')}",
                    source_uri=content_ref,
                )
            ),
            user_key=_text(row.get("token_name") or row.get("user_id")),
            conversation_key=None,
            created_at=_time(row.get("created") or row.get("created_at")),
            completed_at=_time(row.get("completed_at")),
            stable_sequence=_integer(row.get("sequence")),
            expected_input_tokens=_integer(usage.get("prompt_tokens")),
            expected_output_tokens=_integer(body.get("max_tokens")),
            metadata={"source_ref": source_ref},
        )
