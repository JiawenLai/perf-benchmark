from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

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


@dataclass(frozen=True, slots=True)
class MediaLoadLimits:
    max_item_bytes: int
    max_aggregate_bytes: int
    max_items: int
    max_items_per_request: int


@dataclass(slots=True)
class MediaLoadState:
    items: int = 0
    bytes: int = 0


def request_from_json(
    value: str,
    *,
    load_media: bool = False,
    media_limits: MediaLoadLimits | None = None,
    media_state: MediaLoadState | None = None,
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
    return (
        _load_request_media(request, media_limits, media_state)
        if load_media
        else request
    )


def _load_request_media(
    request: RequestTemplate,
    limits: MediaLoadLimits | None,
    state: MediaLoadState | None,
) -> RequestTemplate:
    import hashlib

    limits = limits or MediaLoadLimits(
        32 * 1024 * 1024, 256 * 1024 * 1024, 4096, 32
    )
    state = state or MediaLoadState()
    request_items = 0

    def load(reference: MediaReference) -> MediaReference:
        nonlocal request_items
        request_items += 1
        if request_items > limits.max_items_per_request:
            raise ValueError("request exceeds media_max_items_per_request")
        if state.items + 1 > limits.max_items:
            raise ValueError("selected workload exceeds media_max_items")
        if reference.uri.startswith("data:"):
            import base64

            header, encoded = reference.uri.split(",", 1)
            payload = (
                base64.b64decode(encoded)
                if header.endswith(";base64")
                else encoded.encode("utf-8")
            )
            mime_type = reference.mime_type or header[5:].partition(";")[0] or None
        elif urlsplit(reference.uri).scheme in {"http", "https"}:
            request = Request(reference.uri, headers={"User-Agent": "perf-benchmark/1"})
            with urlopen(request, timeout=30) as response:
                payload = response.read(limits.max_item_bytes + 1)
                mime_type = reference.mime_type or response.headers.get_content_type()
        else:
            path = Path(reference.uri)
            if not path.is_file():
                raise ValueError(f"media file does not exist: {path}")
            with path.open("rb") as stream:
                payload = stream.read(limits.max_item_bytes + 1)
            mime_type = reference.mime_type
        if len(payload) > limits.max_item_bytes:
            raise ValueError("media item exceeds media_max_item_bytes")
        if state.bytes + len(payload) > limits.max_aggregate_bytes:
            raise ValueError("selected workload exceeds media_max_aggregate_bytes")
        if reference.size_bytes is not None and len(payload) != reference.size_bytes:
            raise ValueError(f"prepared media size changed: {reference.uri}")
        if (
            reference.sha256 is not None
            and hashlib.sha256(payload).hexdigest() != reference.sha256
        ):
            raise ValueError(f"prepared media identity changed: {reference.uri}")
        state.items += 1
        state.bytes += len(payload)
        return replace(
            reference,
            payload=payload,
            mime_type=mime_type,
            sha256=reference.sha256 or hashlib.sha256(payload).hexdigest(),
            size_bytes=reference.size_bytes or len(payload),
        )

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
