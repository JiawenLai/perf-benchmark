from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.io.readers import RawRecord


class OpenAIMessagesNormalizer:
    name = "openai-messages"
    version = "2"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        body = _as_mapping(row.get("request_body")) or row
        messages = body.get("messages", row.get("messages"))
        if not isinstance(messages, list) or not messages:
            raise ValueError(f"{raw.source_ref}: missing messages")

        request_id = str(row.get("id") or _stable_id(raw.source_ref))
        usage = _usage(row)
        input_tokens, output_tokens = (
            _optional_int(usage.get("prompt_tokens")),
            _optional_int(usage.get("completion_tokens")),
        )
        requested_max = _optional_int(body.get("max_tokens"))

        return NormalizedRequest(
            source_request_id=request_id,
            input=ChatInput(
                messages=tuple(
                    Message(
                        str(message["role"]),
                        message.get("content"),
                        {
                            str(key): item
                            for key, item in message.items()
                            if key not in {"role", "content"}
                        },
                    )
                    for message in messages
                ),
                tools=tuple(body.get("tools") or ()),
                tool_choice=body.get("tool_choice"),
            ),
            user_key=_optional_str(row.get("token_name") or row.get("user_id")),
            conversation_key=_optional_str(
                row.get("conversation_id") or row.get("conversation_key")
            ),
            created_at=_parse_time(row.get("created") or row.get("created_at")),
            completed_at=_parse_time(row.get("response_completed_at") or row.get("completed_at")),
            stable_sequence=_optional_int(row.get("sequence")),
            expected_input_tokens=input_tokens,
            expected_output_tokens=requested_max or output_tokens,
            metadata={"source_ref": raw.source_ref},
        )


def _as_mapping(value: object) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return dict(parsed) if isinstance(parsed, Mapping) else None
    return None


def _usage(row: Mapping[str, Any]) -> Mapping[str, Any]:
    usage = row.get("usage")
    if isinstance(usage, Mapping):
        return usage
    response = _as_mapping(row.get("response_body"))
    return response["usage"] if response and isinstance(response.get("usage"), Mapping) else {}


def _parse_time(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        text = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    raise ValueError(f"unsupported timestamp: {value!r}")


def _optional_int(value: object) -> int | None:
    return None if value is None else int(value)


def _optional_str(value: object) -> str | None:
    return None if value in (None, "") else str(value)


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode("utf-8")).hexdigest()[:24]
