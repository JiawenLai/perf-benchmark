from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    Message,
    ModelInput,
    RequestTemplate,
    RerankInput,
)


def datetime_to_ns(value: datetime | None) -> int | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1_000_000_000)


def ns_to_datetime(value: int | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value / 1_000_000_000, tz=timezone.utc)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def input_to_obj(value: ModelInput) -> dict[str, Any]:
    if isinstance(value, ChatInput):
        return {
            "kind": "chat",
            "messages": [
                {
                    "role": message.role,
                    "content": _jsonable(message.content),
                    "extra": _jsonable(message.extra),
                }
                for message in value.messages
            ],
            "tools": _jsonable(value.tools),
            "tool_choice": _jsonable(value.tool_choice),
        }
    if isinstance(value, EmbeddingInput):
        return {"kind": "embedding", "texts": list(value.texts)}
    if isinstance(value, CompletionInput):
        return {"kind": "completion", "prompt": value.prompt}
    if isinstance(value, RerankInput):
        return {
            "kind": "rerank",
            "query": value.query,
            "documents": list(value.documents),
        }
    if isinstance(value, AudioInput):
        return {"kind": "audio", "content_ref": value.content_ref, "format": value.format}
    raise TypeError(f"unsupported model input: {type(value)!r}")


def obj_to_input(value: Mapping[str, Any]) -> ModelInput:
    kind = value["kind"]
    if kind == "chat":
        return ChatInput(
            messages=tuple(
                Message(message["role"], message.get("content"), message.get("extra") or {})
                for message in value["messages"]
            ),
            tools=tuple(value.get("tools") or ()),
            tool_choice=value.get("tool_choice"),
        )
    if kind == "embedding":
        return EmbeddingInput(texts=tuple(value["texts"]))
    if kind == "completion":
        return CompletionInput(prompt=value["prompt"])
    if kind == "rerank":
        return RerankInput(query=value["query"], documents=tuple(value["documents"]))
    if kind == "audio":
        return AudioInput(content_ref=value["content_ref"], format=value["format"])
    raise ValueError(f"unsupported model input kind: {kind!r}")


def request_to_json(value: RequestTemplate) -> str:
    return json.dumps(
        {
            "source_request_id": value.source_request_id,
            "input": input_to_obj(value.input),
            "expected_input_tokens": value.expected_input_tokens,
            "max_output_tokens": value.max_output_tokens,
            "historical_created_ns": datetime_to_ns(value.historical_created_at),
            "historical_completed_ns": datetime_to_ns(value.historical_completed_at),
            "metadata": _jsonable(value.metadata),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def request_from_json(value: str) -> RequestTemplate:
    data = json.loads(value)
    return RequestTemplate(
        source_request_id=data["source_request_id"],
        input=obj_to_input(data["input"]),
        expected_input_tokens=data.get("expected_input_tokens"),
        max_output_tokens=data.get("max_output_tokens"),
        historical_created_at=ns_to_datetime(data.get("historical_created_ns")),
        historical_completed_at=ns_to_datetime(data.get("historical_completed_ns")),
        metadata=data.get("metadata") or {},
    )


def mapping_to_json(value: Mapping[str, Any]) -> str:
    return json.dumps(_jsonable(value), ensure_ascii=False, separators=(",", ":"))
