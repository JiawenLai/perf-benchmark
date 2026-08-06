from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace

from perf_benchmark.core.models import CompletionInput, NormalizedRequest
from perf_benchmark.datasets.adapters.common import (
    optional_int as _integer,
    optional_text as _text,
    parse_time as _time,
    stable_id as _id,
)
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.batches import normalize_raw_json_batch


class OpenAICompletionsNormalizer:
    name = "openai-completions"
    version = "1"

    def normalize_batch(self, batch):
        return normalize_raw_json_batch(batch, self._normalize)

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        return self._normalize(raw.value, raw.source_ref)

    def _normalize(self, value: object, source_ref: str) -> NormalizedRequest:
        if not isinstance(value, Mapping):
            raise ValueError(f"{source_ref}: expected an object")
        row = dict(value)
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

                result = OpenAIMessagesNormalizer()._normalize(
                    {**row, "id": row.get("request_id"), "messages": prompt},
                    source_ref,
                )
            else:
                row["max_tokens"] = row.get("output_len")
                result = self._normalize_body(
                    {**row, "id": row.get("request_id")}, source_ref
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
        return self._normalize_body(value, source_ref)

    def _normalize_body(self, value: object, source_ref: str) -> NormalizedRequest:
        if not isinstance(value, Mapping):
            raise ValueError(f"{source_ref}: expected an object")
        row = dict(value)
        body = row.get("request_body") or row
        if isinstance(body, str):
            body = json.loads(body)
        if not isinstance(body, Mapping):
            raise ValueError(f"{source_ref}: request body must be an object")
        prompt = body.get("prompt", row.get("prompt"))
        if not isinstance(prompt, str) or not prompt:
            raise ValueError(f"{source_ref}: prompt must be non-empty text")
        usage = row.get("usage") or {}
        return NormalizedRequest(
            source_request_id=str(row.get("id") or _id(source_ref)),
            input=CompletionInput(prompt),
            user_key=_text(row.get("token_name") or row.get("user_id")),
            conversation_key=None,
            created_at=_time(row.get("created") or row.get("created_at")),
            completed_at=_time(row.get("completed_at")),
            stable_sequence=_integer(row.get("sequence")),
            expected_input_tokens=_integer(usage.get("prompt_tokens")),
            expected_output_tokens=_integer(body.get("max_tokens")),
            metadata={"source_ref": source_ref},
        )
