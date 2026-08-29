from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    MediaReference,
    Message,
    ModelInput,
    RerankInput,
    TextPart,
)


class InputKind(str, Enum):
    CHAT = "chat"
    COMPLETION = "completion"
    EMBEDDING = "embedding"
    RERANK = "rerank"
    AUDIO = "audio"


@dataclass(frozen=True, slots=True)
class MediaLocator:
    """A source media location retained until workload materialization."""

    kind: str
    uri: str
    mime_type: str | None = None
    identity: str | None = None
    size_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"image", "audio", "video"}:
            raise ValueError(f"unsupported media kind: {self.kind!r}")
        if not self.uri:
            raise ValueError("media locator URI must not be empty")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("media locator size must not be negative")


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("tool definition name must not be empty")
        object.__setattr__(self, "payload", _freeze(self.payload))

    def as_mapping(self) -> Mapping[str, Any]:
        value = dict(self.payload)
        value.setdefault("name", self.name)
        return value


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    result: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.call_id or not self.name:
            raise ValueError("tool call identity and name must not be empty")
        object.__setattr__(self, "arguments", _freeze(self.arguments))
        if self.result is not None:
            object.__setattr__(self, "result", _freeze(self.result))


@dataclass(frozen=True, slots=True)
class HistoricalTokenUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def __post_init__(self) -> None:
        for field_name in ("prompt_tokens", "completion_tokens"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} must not be negative")


@dataclass(frozen=True, slots=True)
class Sample:
    """Source-format-independent workload facts produced by a Dataset Profile."""

    source_request_id: str
    model_input: ModelInput
    input_kind: InputKind
    source_order: int
    request_projection_id: str | None = None
    user_key: str | None = None
    conversation_key: str | None = None
    session_key: str | None = None
    turn_ordinal: int | None = None
    source_created_at: datetime | None = None
    source_completed_at: datetime | None = None
    historical_usage: HistoricalTokenUsage = field(default_factory=HistoricalTokenUsage)
    prepared_input_token_count: int | None = None
    requested_output_limit: int | None = None
    historical_response: Any = None
    tool_calls: tuple[ToolCall, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    generated_session: bool = False

    def __post_init__(self) -> None:
        if not self.source_request_id:
            raise ValueError("source_request_id must not be empty")
        if self.source_order < 0:
            raise ValueError("source_order must not be negative")
        if self.turn_ordinal is not None and self.turn_ordinal < 0:
            raise ValueError("turn_ordinal must not be negative")
        if self.request_projection_id == "":
            raise ValueError("Request Projection identity must not be empty")
        if self.session_key == "":
            raise ValueError("Session identity must not be empty")
        for field_name in ("prepared_input_token_count", "requested_output_limit"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} must not be negative")
        if (
            self.source_created_at
            and self.source_completed_at
            and self.source_completed_at < self.source_created_at
        ):
            raise ValueError("source completion cannot precede source creation")
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls))
        object.__setattr__(self, "metadata", _freeze(self.metadata))


@dataclass(frozen=True, slots=True)
class NormalizationRejection:
    source_ref: str
    code: str
    message: str
    profile_identity: str = ""


@dataclass(frozen=True, slots=True)
class Corpus:
    """Identity-bearing locator for one published canonical population."""

    location: Path
    schema_version: str = "canonical-workload-v6"
    record_format: str = "parquet"
    artifact_identity: str = ""
    cache_status: str = field(default="unknown", compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", Path(self.location).resolve())
        if not self.schema_version or not self.record_format:
            raise ValueError("Corpus schema and record format must not be empty")
        if self.cache_status not in {"unknown", "miss", "hit", "bypass"}:
            raise ValueError("Corpus cache status is invalid")


def _freeze(value: Mapping[str, Any]) -> Mapping[str, Any]:
    return {str(key): _freeze_value(item) for key, item in value.items()}


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return _freeze(value)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    return value


def _jsonable(value: Any) -> Any:
    if isinstance(value, MediaLocator):
        return {
            "_canonical_type": "media-locator",
            "kind": value.kind,
            "uri": value.uri,
            "mime_type": value.mime_type,
            "identity": value.identity,
            "size_bytes": value.size_bytes,
        }
    if isinstance(value, MediaReference):
        return {
            "_canonical_type": "media-reference",
            "kind": value.kind,
            "uri": value.uri,
            "mime_type": value.mime_type,
            "sha256": value.sha256,
            "size_bytes": value.size_bytes,
            "source_uri": value.source_uri,
        }
    if isinstance(value, TextPart):
        return {"_canonical_type": "text-part", "text": value.text}
    if isinstance(value, ToolDefinition):
        return {
            "_canonical_type": "tool-definition",
            "name": value.name,
            "payload": _jsonable(value.payload),
        }
    if isinstance(value, ToolCall):
        return {
            "_canonical_type": "tool-call",
            "call_id": value.call_id,
            "name": value.name,
            "arguments": _jsonable(value.arguments),
            "result": _jsonable(value.result),
        }
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, datetime):
        return {"_canonical_type": "datetime", "value": value.isoformat()}
    return value


def _from_jsonable(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_from_jsonable(item) for item in value)
    if not isinstance(value, Mapping):
        return value
    marker = value.get("_canonical_type")
    if marker == "media-locator":
        return MediaLocator(
            value["kind"],
            value["uri"],
            value.get("mime_type"),
            value.get("identity"),
            value.get("size_bytes"),
        )
    if marker == "media-reference":
        return MediaReference(
            kind=value["kind"],
            uri=value["uri"],
            mime_type=value.get("mime_type"),
            sha256=value.get("sha256"),
            size_bytes=value.get("size_bytes"),
            source_uri=value.get("source_uri"),
        )
    if marker == "text-part":
        return TextPart(value["text"])
    if marker == "tool-definition":
        return ToolDefinition(value["name"], value.get("payload") or {})
    if marker == "tool-call":
        return ToolCall(
            value["call_id"],
            value["name"],
            value.get("arguments") or {},
            value.get("result"),
        )
    if marker == "datetime":
        return datetime.fromisoformat(value["value"])
    return {
        str(key): _from_jsonable(item) for key, item in value.items() if key != "_canonical_type"
    }


def _input_to_obj(value: ModelInput) -> dict[str, Any]:
    if isinstance(value, ChatInput):
        return {
            "kind": InputKind.CHAT.value,
            "messages": [
                {
                    "role": item.role,
                    "content": _jsonable(item.content),
                    "extra": _jsonable(item.extra),
                }
                for item in value.messages
            ],
            "tools": _jsonable(value.tools),
            "tool_choice": _jsonable(value.tool_choice),
        }
    if isinstance(value, CompletionInput):
        return {"kind": InputKind.COMPLETION.value, "prompt": value.prompt}
    if isinstance(value, EmbeddingInput):
        return {"kind": InputKind.EMBEDDING.value, "texts": _jsonable(value.texts)}
    if isinstance(value, RerankInput):
        return {
            "kind": InputKind.RERANK.value,
            "query": value.query,
            "documents": _jsonable(value.documents),
        }
    if isinstance(value, AudioInput):
        return {"kind": InputKind.AUDIO.value, "media": _jsonable(value.media)}
    raise TypeError(f"unsupported model input: {type(value)!r}")


def _input_from_obj(value: Mapping[str, Any]) -> ModelInput:
    kind = value["kind"]
    if kind == InputKind.CHAT.value:
        return ChatInput(
            messages=tuple(
                Message(
                    item["role"],
                    _from_jsonable(item.get("content")),
                    _from_jsonable(item.get("extra") or {}),
                )
                for item in value["messages"]
            ),
            tools=tuple(_from_jsonable(value.get("tools") or ())),
            tool_choice=_from_jsonable(value.get("tool_choice")),
        )
    if kind == InputKind.COMPLETION.value:
        return CompletionInput(value["prompt"])
    if kind == InputKind.EMBEDDING.value:
        return EmbeddingInput(tuple(_from_jsonable(value["texts"])))
    if kind == InputKind.RERANK.value:
        return RerankInput(value["query"], tuple(_from_jsonable(value["documents"])))
    if kind == InputKind.AUDIO.value:
        return AudioInput(_from_jsonable(value["media"]))
    raise ValueError(f"unsupported canonical input kind: {kind!r}")


def record_to_obj(record: Sample) -> dict[str, Any]:
    usage = record.historical_usage
    return {
        "source_request_id": record.source_request_id,
        "model_input": _input_to_obj(record.model_input),
        "input_kind": record.input_kind.value,
        "source_order": record.source_order,
        "user_key": record.user_key,
        "request_projection_id": record.request_projection_id,
        "conversation_key": record.conversation_key,
        "session_key": record.session_key,
        "turn_ordinal": record.turn_ordinal,
        "source_created_at": _jsonable(record.source_created_at),
        "source_completed_at": _jsonable(record.source_completed_at),
        "historical_usage": {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
        },
        "prepared_input_token_count": record.prepared_input_token_count,
        "requested_output_limit": record.requested_output_limit,
        "historical_response": _jsonable(record.historical_response),
        "tool_calls": _jsonable(record.tool_calls),
        "metadata": _jsonable(record.metadata),
        "generated_session": record.generated_session,
    }


def record_from_obj(value: Mapping[str, Any]) -> Sample:
    return Sample(
        source_request_id=str(value["source_request_id"]),
        model_input=_input_from_obj(value["model_input"]),
        input_kind=InputKind(value["input_kind"]),
        source_order=int(value["source_order"]),
        user_key=value.get("user_key"),
        request_projection_id=value.get("request_projection_id"),
        conversation_key=value.get("conversation_key"),
        session_key=value.get("session_key"),
        turn_ordinal=value.get("turn_ordinal"),
        source_created_at=_from_jsonable(value.get("source_created_at")),
        source_completed_at=_from_jsonable(value.get("source_completed_at")),
        historical_usage=HistoricalTokenUsage(**(value.get("historical_usage") or {})),
        prepared_input_token_count=value.get("prepared_input_token_count"),
        requested_output_limit=value.get("requested_output_limit"),
        historical_response=_from_jsonable(value.get("historical_response")),
        tool_calls=tuple(_from_jsonable(value.get("tool_calls") or ())),
        metadata=_from_jsonable(value.get("metadata") or {}),
        generated_session=bool(value.get("generated_session", False)),
    )


def record_to_json(record: Sample) -> str:
    return json.dumps(
        record_to_obj(record),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def record_from_json(value: str) -> Sample:
    return record_from_obj(json.loads(value))


__all__ = [
    "Corpus",
    "HistoricalTokenUsage",
    "InputKind",
    "MediaLocator",
    "NormalizationRejection",
    "Sample",
    "ToolCall",
    "ToolDefinition",
    "record_from_json",
    "record_from_obj",
    "record_to_json",
    "record_to_obj",
]
