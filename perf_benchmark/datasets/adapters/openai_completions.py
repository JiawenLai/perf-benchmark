from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime, timezone
from dataclasses import replace

from perf_benchmark.core.models import CompletionInput, NormalizedRequest
from perf_benchmark.datasets.io.readers import RawRecord


class OpenAICompletionsNormalizer:
    name = "openai-completions"
    version = "1"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        if "input_len" in row or "request_id" in row:
            prompt = row.get("prompt")
            if isinstance(prompt, str) and prompt.lstrip().startswith("["):
                try:
                    prompt = json.loads(prompt)
                except json.JSONDecodeError:
                    pass
            if isinstance(prompt, list):
                from perf_benchmark.datasets.adapters.openai_messages import (
                    OpenAIMessagesNormalizer,
                )

                result = OpenAIMessagesNormalizer().normalize(
                    RawRecord(
                        {**row, "id": row.get("request_id"), "messages": prompt}, raw.source_ref
                    )
                )
            else:
                row["max_tokens"] = row.get("output_len")
                result = self._normalize_body(
                    RawRecord({**row, "id": row.get("request_id")}, raw.source_ref)
                )
            metadata = dict(result.metadata)
            for key, cast in (("interval", float), ("cache_hit_rate", float)):
                if row.get(key) is not None:
                    metadata[f"{key}_seconds" if key == "interval" else key] = cast(row[key])
            return replace(
                result,
                source_request_id=str(row.get("request_id") or result.source_request_id),
                expected_input_tokens=_integer(row.get("input_len")),
                expected_output_tokens=_integer(row.get("output_len")),
                created_at=_time(row.get("timestamp")) or result.created_at,
                metadata=metadata,
            )
        return self._normalize_body(raw)

    def _normalize_body(self, raw: RawRecord) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        body = row.get("request_body") or row
        if isinstance(body, str):
            body = json.loads(body)
        if not isinstance(body, Mapping):
            raise ValueError(f"{raw.source_ref}: request body must be an object")
        prompt = body.get("prompt", row.get("prompt"))
        if not isinstance(prompt, str) or not prompt:
            raise ValueError(f"{raw.source_ref}: prompt must be non-empty text")
        usage = row.get("usage") or {}
        return NormalizedRequest(
            source_request_id=str(row.get("id") or _id(raw.source_ref)),
            input=CompletionInput(prompt),
            user_key=_text(row.get("token_name") or row.get("user_id")),
            conversation_key=None,
            created_at=_time(row.get("created") or row.get("created_at")),
            completed_at=_time(row.get("completed_at")),
            stable_sequence=_integer(row.get("sequence")),
            expected_input_tokens=_integer(usage.get("prompt_tokens")),
            expected_output_tokens=_integer(body.get("max_tokens")),
            metadata={"source_ref": raw.source_ref},
        )


class TimeReplayNormalizer(OpenAICompletionsNormalizer):
    name = "time-replay"
    version = "1"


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
