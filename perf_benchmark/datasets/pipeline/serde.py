from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    MediaReference,
    Message,
    ModelInput,
    RequestTemplate,
    RerankInput,
    TextPart,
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
    from perf_benchmark.datasets.preparation import MediaLocator

    if isinstance(value, MediaLocator):
        return {
            "type": "media-reference",
            "kind": value.kind,
            "uri": value.uri,
            "mime_type": value.mime_type,
            "sha256": value.identity,
            "size_bytes": value.size_bytes,
            "source_uri": value.uri,
        }
    if isinstance(value, TextPart):
        return {"type": "text", "text": value.text}
    if isinstance(value, MediaReference):
        return {
            "type": "media-reference",
            "kind": value.kind,
            "uri": value.uri,
            "mime_type": value.mime_type,
            "sha256": value.sha256,
            "size_bytes": value.size_bytes,
            "source_uri": value.source_uri,
        }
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
        return {"kind": "audio", "media": _jsonable(value.media)}
    raise TypeError(f"unsupported model input: {type(value)!r}")


def obj_to_input(value: Mapping[str, Any]) -> ModelInput:
    kind = value["kind"]
    if kind == "chat":
        return ChatInput(
            messages=tuple(
                Message(
                    message["role"],
                    _obj_to_content(message.get("content")),
                    message.get("extra")
                    or {
                        key: item
                        for key, item in message.items()
                        if key not in {"role", "content", "extra"}
                    },
                )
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
        media = value.get("media")
        if isinstance(media, Mapping):
            return AudioInput(_obj_to_media(media))
        return AudioInput(content_ref=value["content_ref"], format=value["format"])
    raise ValueError(f"unsupported model input kind: {kind!r}")


def _obj_to_media(value: Mapping[str, Any]) -> MediaReference:
    return MediaReference(
        kind=str(value["kind"]),
        uri=str(value["uri"]),
        mime_type=value.get("mime_type"),
        sha256=value.get("sha256"),
        size_bytes=value.get("size_bytes"),
        source_uri=value.get("source_uri"),
    )


def _obj_to_content(value: Any):
    if not isinstance(value, list):
        return value
    parts = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError("canonical message content parts must be objects")
        if item.get("type") == "text":
            parts.append(TextPart(str(item.get("text", ""))))
        elif item.get("type") == "media-reference":
            parts.append(_obj_to_media(item))
        else:
            raise ValueError(f"unsupported canonical content part: {item.get('type')!r}")
    return tuple(parts)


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


def request_from_json(
    value: str,
    *,
    load_media: bool = False,
    media_max_bytes: int | None = None,
) -> RequestTemplate:
    data = json.loads(value)
    request = RequestTemplate(
        source_request_id=data["source_request_id"],
        input=obj_to_input(data["input"]),
        expected_input_tokens=data.get("expected_input_tokens"),
        max_output_tokens=data.get("max_output_tokens"),
        historical_created_at=ns_to_datetime(data.get("historical_created_ns")),
        historical_completed_at=ns_to_datetime(data.get("historical_completed_ns")),
        metadata=data.get("metadata") or {},
    )
    return _load_request_media(request, media_max_bytes) if load_media else request


def _load_request_media(
    request: RequestTemplate,
    max_bytes: int | None,
) -> RequestTemplate:
    if max_bytes is None or max_bytes <= 0:
        raise ValueError("prepared media loading requires a positive byte bound")
    loaded_bytes = 0

    def load(reference: MediaReference) -> MediaReference:
        nonlocal loaded_bytes
        if reference.uri.startswith(("data:", "http://", "https://")):
            raise ValueError("Prepared Workload media reference must be local")
        remaining = max_bytes - loaded_bytes
        if remaining <= 0:
            raise MemoryError("prepared request media exceeds the feed byte bound")
        with Path(reference.uri).open("rb") as stream:
            payload = stream.read(remaining + 1)
        if len(payload) > remaining:
            raise MemoryError("prepared request media exceeds the feed byte bound")
        loaded_bytes += len(payload)
        return replace(reference, payload=payload)

    model_input = request.input
    if isinstance(model_input, ChatInput):
        messages = []
        for message in model_input.messages:
            content = message.content
            if isinstance(content, tuple):
                content = tuple(
                    load(part) if isinstance(part, MediaReference) else part
                    for part in content
                )
            messages.append(replace(message, content=content))
        model_input = replace(model_input, messages=tuple(messages))
    elif isinstance(model_input, AudioInput):
        model_input = AudioInput(load(model_input.media))
    return replace(request, input=model_input)


def mapping_to_json(value: Mapping[str, Any]) -> str:
    return json.dumps(_jsonable(value), ensure_ascii=False, separators=(",", ":"))
