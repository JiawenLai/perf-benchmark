from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from perf_benchmark.core.models import (
    ChatInput,
    CompletionInput,
    Message,
    NormalizedRequest,
)
from perf_benchmark.datasets.io.readers import RawRecord


class CostrictNormalizer:
    name = "costrict"
    version = "1"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        response = row.get("response_body")
        if response in (None, ""):
            response = row.get("response_content")
        if response in (None, ""):
            raise ValueError(f"{raw.source_ref}: response is required")

        compressed = row.get("compressed_prompt")
        body = (
            {"messages": _array(compressed, field="compressed_prompt")}
            if compressed is not None
            else _mapping(row.get("request_body"), field="request_body")
        )
        input_value = _input(body)
        usage = _optional_mapping(row.get("usage")) or _response_usage(response)
        output_tokens = _integer(usage.get("completion_tokens"))
        if output_tokens is None:
            output_tokens = _integer(body.get("max_tokens"))
        request_id = row.get("id")
        if request_id in (None, ""):
            request_id = _stable_id(raw.source_ref)
        return NormalizedRequest(
            source_request_id=str(request_id),
            input=input_value,
            user_key=None,
            conversation_key=None,
            created_at=None,
            completed_at=None,
            stable_sequence=None,
            expected_input_tokens=_integer(usage.get("prompt_tokens")),
            expected_output_tokens=output_tokens,
            metadata={"source_ref": raw.source_ref, "adapter": self.name},
        )


def _input(body: Mapping[str, Any]) -> ChatInput | CompletionInput:
    prompt = body.get("prompt")
    if prompt is not None:
        if not isinstance(prompt, str) or not prompt:
            raise ValueError("request_body.prompt must be non-empty text")
        return CompletionInput(prompt)
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("request_body must contain prompt or messages")
    normalized = []
    for message in messages:
        if not isinstance(message, Mapping):
            raise ValueError("request_body.messages entries must be objects")
        normalized.append(Message(str(message.get("role") or ""), message.get("content")))
    tools = body.get("tools") or []
    if not isinstance(tools, list):
        raise ValueError("request_body.tools must be an array")
    return ChatInput(tuple(normalized), tuple(tools), body.get("tool_choice"))


def _response_usage(response: object) -> Mapping[str, Any]:
    direct = _optional_mapping(response)
    if direct is not None:
        usage = direct.get("usage")
        return usage if isinstance(usage, Mapping) else {}
    if not isinstance(response, str):
        return {}
    latest: Mapping[str, Any] = {}
    for line in response.splitlines():
        payload = line.strip()
        if not payload.startswith("data:"):
            continue
        payload = payload.removeprefix("data:").strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError as error:
            raise ValueError("response_body contains invalid SSE JSON") from error
        if isinstance(chunk, Mapping) and isinstance(chunk.get("usage"), Mapping):
            latest = chunk["usage"]
    return latest


def _mapping(value: object, *, field: str) -> Mapping[str, Any]:
    parsed = _decoded(value)
    if not isinstance(parsed, Mapping):
        raise ValueError(f"{field} must be an object or encoded object")
    return parsed


def _optional_mapping(value: object) -> Mapping[str, Any] | None:
    parsed = _decoded(value)
    return parsed if isinstance(parsed, Mapping) else None


def _array(value: object, *, field: str) -> list[Any]:
    parsed = _decoded(value)
    if not isinstance(parsed, list):
        raise ValueError(f"{field} must be an array or encoded array")
    return parsed


def _decoded(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _integer(value: object) -> int | None:
    return None if value is None else int(value)


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()[:24]
