from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from perf_benchmark.core.models import AudioInput, NormalizedRequest
from perf_benchmark.datasets.io.readers import RawRecord


class OpenAIAudioNormalizer:
    name = "openai-audio"
    version = "1"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        body = row.get("request_body") or row
        if not isinstance(body, Mapping):
            raise ValueError(f"{raw.source_ref}: request body must be an object")
        content_ref = body.get("audio_path") or body.get("content_ref") or body.get("file")
        if not isinstance(content_ref, str) or not content_ref:
            raise ValueError(f"{raw.source_ref}: missing audio file reference")
        audio_format = body.get("format") or Path(content_ref).suffix.lstrip(".")
        if not isinstance(audio_format, str) or not audio_format:
            raise ValueError(f"{raw.source_ref}: missing audio format")
        usage = row.get("usage") if isinstance(row.get("usage"), Mapping) else {}
        return NormalizedRequest(
            source_request_id=str(row.get("id") or _id(raw.source_ref)),
            input=AudioInput(content_ref, audio_format),
            user_key=_text(row.get("token_name") or row.get("user_id")),
            conversation_key=None,
            created_at=_time(row.get("created") or row.get("created_at")),
            completed_at=_time(row.get("completed_at")),
            stable_sequence=_integer(row.get("sequence")),
            expected_input_tokens=_integer(usage.get("prompt_tokens")),
            expected_output_tokens=_integer(body.get("max_tokens")),
            metadata={"source_ref": raw.source_ref},
        )


def _time(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _integer(value):
    return None if value is None else int(value)


def _text(value):
    return None if value in (None, "") else str(value)


def _id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()[:24]
