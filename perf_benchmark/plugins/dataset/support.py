from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

from pydantic import BaseModel, ConfigDict

from perf_benchmark.core.models import (
    Message,
    TextPart,
)
from perf_benchmark.corpus import (
    InputKind,
    MediaLocator,
)
from perf_benchmark.corpus.normalization import (
    InputBatch,
    source_values,
)


class EmptyDatasetSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _row(batch: InputBatch, index: int) -> dict[str, Any]:
    row = source_values(batch, index)
    if not isinstance(row, Mapping):
        raise ValueError(f"{batch.context.source_references[index]}: expected an object")
    return dict(row)


def _accepted_one_per_source(batch: InputBatch) -> dict[str, int]:
    return {source_ref: 1 for source_ref in batch.context.source_references}


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()


def _optional_non_negative_int(value: object, source_ref: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{source_ref}: expected a non-negative integer")
    return value


def _required_text(row: Mapping[str, Any], field_name: str, source_ref: str) -> str:
    value = row.get(field_name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: {field_name} must be non-empty text")
    return value


def _required_non_negative_int(row: Mapping[str, Any], field_name: str, source_ref: str) -> int:
    value = row.get(field_name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{source_ref}: {field_name} must be a non-negative integer")
    return value


def _required_datetime(row: Mapping[str, Any], field_name: str, source_ref: str) -> datetime:
    value = _optional_datetime(row.get(field_name), source_ref)
    if value is None:
        raise ValueError(f"{source_ref}: {field_name} must be an ISO-8601 timestamp")
    return value


def _optional_datetime(value: object, source_ref: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: timestamp must be ISO-8601 text")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{source_ref}: invalid ISO-8601 timestamp") from error


def _message(value: object, source_ref: str) -> Message:
    if not isinstance(value, Mapping):
        raise ValueError(f"{source_ref}: each message must be an object")
    role = value.get("role")
    if not isinstance(role, str) or not role:
        raise ValueError(f"{source_ref}: message role must be non-empty text")
    content = _content(value.get("content"), source_ref)
    extra = {
        str(key): _copy_json(item) for key, item in value.items() if key not in {"role", "content"}
    }
    return Message(role, content, extra)


def _content(value: object, source_ref: str):
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        raise ValueError(f"{source_ref}: message content must be text or content parts")
    parts: list[object] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError(f"{source_ref}: content part must be an object")
        kind = item.get("type")
        if kind in {"text", "input_text"}:
            text = item.get("text")
            if not isinstance(text, str):
                raise ValueError(f"{source_ref}: text content part is missing text")
            parts.append(TextPart(text))
            continue
        media_kind, uri, mime_type = _media(item)
        if media_kind is None or not isinstance(uri, str) or not uri:
            raise ValueError(f"{source_ref}: unsupported content part {kind!r}")
        resolved_uri = _resolve_media_uri(uri, source_ref)
        parts.append(
            MediaLocator(
                media_kind,
                resolved_uri,
                mime_type=mime_type or mimetypes.guess_type(urlsplit(uri).path)[0],
            )
        )
    return tuple(parts)


def _media(value: Mapping[str, Any]) -> tuple[str | None, object, str | None]:
    kind = value.get("type")
    if kind in {"image_url", "input_image"}:
        nested = value.get("image_url")
        uri = nested.get("url") if isinstance(nested, Mapping) else nested
        return "image", uri, _data_uri_mime(uri)
    if kind in {"audio_url", "input_audio"}:
        nested = value.get("audio_url") or value.get("input_audio")
        uri = nested.get("url") or nested.get("data") if isinstance(nested, Mapping) else nested
        media_format = nested.get("format") if isinstance(nested, Mapping) else None
        return "audio", uri, None if not media_format else f"audio/{media_format}"
    if kind in {"video_url", "input_video"}:
        nested = value.get("video_url")
        uri = nested.get("url") if isinstance(nested, Mapping) else nested
        return "video", uri, _data_uri_mime(uri)
    return None, None, None


def _data_uri_mime(value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith("data:"):
        return None
    media_type = value[5:].partition(",")[0].partition(";")[0]
    return media_type or None


def _resolve_media_uri(uri: str, source_ref: str) -> str:
    if uri.startswith("data:") or urlsplit(uri).scheme or Path(uri).is_absolute():
        return uri
    source_path = source_ref
    if ":$" in source_path:
        source_path = source_path.split(":$", 1)[0]
    else:
        prefix, separator, suffix = source_path.rpartition(":")
        if separator and suffix.isdigit():
            source_path = prefix
    path = Path(source_path)
    if not path.is_absolute():
        return uri
    return str((path.parent / uri).resolve())


def _copy_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _copy_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return tuple(_copy_json(item) for item in value)
    return value


__all__ = [
    "EmptyDatasetSettings",
]
