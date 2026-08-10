from __future__ import annotations

import base64
import binascii
import hashlib
import io
import mimetypes
import os
import re
import shutil
import urllib.parse
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

import pyarrow as pa

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    MediaReference,
    RequestTemplate,
)
from perf_benchmark.datasets.preparation.serde import request_from_json, request_to_json


@dataclass(frozen=True, slots=True)
class MediaLimits:
    max_item_bytes: int = 32 * 1024 * 1024
    max_aggregate_bytes: int = 256 * 1024 * 1024
    max_items: int = 4096
    max_items_per_request: int = 32

    def __post_init__(self) -> None:
        if min(
            self.max_item_bytes,
            self.max_aggregate_bytes,
            self.max_items,
            self.max_items_per_request,
        ) <= 0:
            raise ValueError("media limits must be positive")


class PreparedMediaStore:
    def __init__(
        self,
        building_dir: Path,
        published_dir: Path,
        limits: MediaLimits,
        *,
        source_root: Path | None = None,
        capabilities: Mapping[str, object] | None = None,
    ) -> None:
        self.building_dir = building_dir
        self.published_dir = published_dir
        media_capabilities = capabilities or {}
        self.limits = _effective_limits(limits, media_capabilities)
        self.capabilities = capabilities
        self.source_root = source_root
        self.reference_count = 0
        self.total_bytes = 0
        self._identities: dict[str, tuple[str, int, str]] = {}
        self._kinds: set[str] = set()

    @property
    def has_media(self) -> bool:
        return bool(self._identities)

    def localize_batch(self, batch: pa.RecordBatch) -> pa.RecordBatch:
        request_index = batch.schema.get_field_index("request_json")
        if request_index < 0:
            return batch
        source_index = batch.schema.get_field_index("source_ref")
        values = batch.column(request_index)
        if not any(_may_contain_media(values[index].as_py()) for index in range(batch.num_rows)):
            return batch
        localized = []
        changed = False
        for index in range(batch.num_rows):
            raw = values[index].as_py()
            if not _may_contain_media(raw):
                localized.append(raw)
                continue
            source_ref = batch.column(source_index)[index].as_py()
            request = request_from_json(raw)
            updated = self.localize_request(request, source_ref)
            localized.append(request_to_json(updated))
            changed = True
        if not changed:
            return batch
        columns = [batch.column(index) for index in range(batch.num_columns)]
        columns[request_index] = pa.array(localized, type=batch.schema.field(request_index).type)
        return pa.RecordBatch.from_arrays(columns, schema=batch.schema)

    def localize_request(self, request: RequestTemplate, source_ref: str) -> RequestTemplate:
        model_input = request.input
        media_parts: list[MediaReference] = []
        request_kinds: set[str] = set()
        placement = None
        if isinstance(model_input, ChatInput):
            placement = "message-content"
            for message in model_input.messages:
                if isinstance(message.content, tuple):
                    media_parts.extend(
                        part for part in message.content if isinstance(part, MediaReference)
                    )
        elif isinstance(model_input, AudioInput):
            placement = "model-input"
            media_parts.append(model_input.media)
        references = len(media_parts)
        request_kinds.update(part.kind for part in media_parts)
        if references > self.limits.max_items_per_request:
            raise ValueError(
                f"{source_ref}: media item count {references} exceeds per-request limit "
                f"{self.limits.max_items_per_request}"
            )
        if references and self.capabilities is not None:
            allowed_kinds = set(self.capabilities.get("kinds") or ())
            placements = set(self.capabilities.get("placements") or ())
            unsupported = request_kinds - allowed_kinds
            if unsupported:
                raise ValueError(
                    f"{source_ref}: protocol does not support media kinds {sorted(unsupported)}"
                )
            if placement not in placements:
                raise ValueError(
                    f"{source_ref}: protocol does not support media placement {placement!r}"
                )
            if len(request_kinds) > 1 and not self.capabilities.get("mixed_kinds", False):
                raise ValueError(f"{source_ref}: protocol does not support mixed media kinds")
        localized_parts = iter(
            self.localize(part, source_ref) for part in media_parts
        )
        if isinstance(model_input, ChatInput):
            messages = []
            for message in model_input.messages:
                if isinstance(message.content, str):
                    messages.append(message)
                    continue
                parts = tuple(
                    next(localized_parts) if isinstance(part, MediaReference) else part
                    for part in message.content
                )
                messages.append(replace(message, content=parts))
            model_input = replace(model_input, messages=tuple(messages))
        elif isinstance(model_input, AudioInput):
            model_input = AudioInput(next(localized_parts))
        return replace(request, input=model_input)

    def localize(self, reference: MediaReference, source_ref: str) -> MediaReference:
        if self.reference_count >= self.limits.max_items:
            raise ValueError(f"dataset media count exceeds limit {self.limits.max_items}")
        payload, mime_type = _read_media(
            reference,
            source_ref,
            max_bytes=self.limits.max_item_bytes,
            source_root=self.source_root,
        )
        _validate_media(reference.kind, mime_type, payload, source_ref)
        digest = hashlib.sha256(payload).hexdigest()
        suffix = _media_suffix(reference.uri, mime_type)
        destination = self.building_dir / reference.kind / f"{digest}{suffix}"
        published = self.published_dir / reference.kind / destination.name
        if digest not in self._identities:
            if self.total_bytes + len(payload) > self.limits.max_aggregate_bytes:
                raise ValueError(
                    f"dataset media bytes exceed aggregate limit "
                    f"{self.limits.max_aggregate_bytes}"
                )
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_suffix(destination.suffix + ".tmp")
            temporary.write_bytes(payload)
            os.replace(temporary, destination)
            self._identities[digest] = (reference.kind, len(payload), mime_type)
            self._kinds.add(reference.kind)
            self.total_bytes += len(payload)
        self.reference_count += 1
        return MediaReference(
            reference.kind,
            str(published),
            mime_type=mime_type,
            sha256=digest,
            size_bytes=len(payload),
            source_uri=reference.source_uri or reference.uri,
        )

    def facts(self) -> dict[str, object]:
        return {
            "store_version": "prepared-media-v1",
            "reference_count": self.reference_count,
            "unique_count": len(self._identities),
            "total_bytes": self.total_bytes,
            "kinds": sorted(self._kinds),
            "identities": sorted(self._identities),
        }

    def publish(self) -> None:
        if not self.has_media:
            shutil.rmtree(self.building_dir, ignore_errors=True)
            return
        if self.published_dir.exists():
            shutil.rmtree(self.published_dir)
        os.replace(self.building_dir, self.published_dir)

    def discard(self) -> None:
        shutil.rmtree(self.building_dir, ignore_errors=True)


_SOURCE_LINE = re.compile(r"^(.*):(?:\d+|\$)$")
_MEDIA_FIELD = re.compile(
    r'"(?:image_url|input_image|audio_url|input_audio|video_url|input_video|media)"'
)


def _may_contain_media(value: str) -> bool:
    return _MEDIA_FIELD.search(value) is not None


def _capability_limit(capabilities: Mapping[str, object], key: str, default: int) -> int:
    value = capabilities.get(key)
    if value is None:
        return default
    limit = int(value)
    if limit <= 0:
        raise ValueError(f"protocol media capability {key} must be positive")
    return limit


def _effective_limits(
    limits: MediaLimits, capabilities: Mapping[str, object]
) -> MediaLimits:
    if not capabilities.get("kinds"):
        return limits
    aggregate_bytes = min(
        limits.max_aggregate_bytes,
        _capability_limit(capabilities, "max_aggregate_bytes", limits.max_aggregate_bytes),
    )
    return MediaLimits(
        max_item_bytes=min(
            limits.max_item_bytes,
            _capability_limit(capabilities, "max_item_bytes", limits.max_item_bytes),
            aggregate_bytes,
        ),
        max_aggregate_bytes=aggregate_bytes,
        max_items=min(
            limits.max_items,
            _capability_limit(capabilities, "max_items", limits.max_items),
        ),
        max_items_per_request=min(
            limits.max_items,
            limits.max_items_per_request,
            _capability_limit(
                capabilities, "max_items_per_request", limits.max_items_per_request
            ),
        ),
    )


def _read_media(
    reference: MediaReference,
    source_ref: str,
    *,
    max_bytes: int,
    source_root: Path | None,
) -> tuple[bytes, str]:
    uri = reference.uri
    if uri.startswith("data:"):
        header, separator, encoded = uri.partition(",")
        if not separator or ";base64" not in header:
            raise ValueError(f"{source_ref}: media data URI must use base64 encoding")
        if _base64_decoded_size(encoded, source_ref) > max_bytes:
            raise ValueError(
                f"{source_ref}: media item exceeds limit {max_bytes} before decoding"
            )
        try:
            payload = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError(f"{source_ref}: corrupt base64 media payload") from error
        mime_type = header[5:].partition(";")[0]
    elif urllib.parse.urlparse(uri).scheme in {"http", "https"}:
        request = urllib.request.Request(uri, headers={"User-Agent": "perf-benchmark/1"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                declared = response.headers.get_content_type()
                payload = _bounded_read(response, max_bytes)
        except (OSError, urllib.error.URLError) as error:
            raise ValueError(f"{source_ref}: failed to localize remote media {uri!r}") from error
        mime_type = reference.mime_type or declared
    else:
        path = Path(uri).expanduser()
        if not path.is_absolute():
            origin = _source_path(source_ref, source_root)
            path = (origin.parent / path).resolve()
        if not path.is_file():
            raise ValueError(f"{source_ref}: media file does not exist: {path}")
        if path.stat().st_size > max_bytes:
            raise ValueError(
                f"{source_ref}: media item exceeds limit {max_bytes}: {path.stat().st_size} bytes"
            )
        payload = path.read_bytes()
        mime_type = reference.mime_type or mimetypes.guess_type(path.name)[0]
    if len(payload) > max_bytes:
        raise ValueError(
            f"{source_ref}: media item exceeds limit {max_bytes}: {len(payload)} bytes"
        )
    if not payload:
        raise ValueError(f"{source_ref}: media payload is empty")
    return payload, mime_type or "application/octet-stream"


def _base64_decoded_size(encoded: str, source_ref: str) -> int:
    if len(encoded) % 4:
        raise ValueError(f"{source_ref}: corrupt base64 media payload")
    padding = int(encoded.endswith("=")) + int(encoded.endswith("=="))
    return len(encoded) // 4 * 3 - padding


def _bounded_read(stream, max_bytes: int) -> bytes:
    chunks, size = [], 0
    while chunk := stream.read(min(1024 * 1024, max_bytes + 1 - size)):
        chunks.append(chunk)
        size += len(chunk)
        if size > max_bytes:
            break
    return b"".join(chunks)


def _source_path(source_ref: str, source_root: Path | None) -> Path:
    match = _SOURCE_LINE.match(source_ref)
    value = match.group(1) if match else source_ref
    path = Path(value)
    if path.is_absolute():
        return path
    if source_root is not None:
        root = source_root.parent if source_root.is_file() else source_root
        return (root / path).resolve()
    return (Path.cwd() / path).resolve()


def _media_suffix(uri: str, mime_type: str) -> str:
    suffix = Path(urllib.parse.urlparse(uri).path).suffix.lower()
    if suffix and len(suffix) <= 10:
        return suffix
    return mimetypes.guess_extension(mime_type) or ".bin"


def _validate_media(kind: str, mime_type: str, payload: bytes, source_ref: str) -> None:
    if not mime_type.startswith(f"{kind}/"):
        raise ValueError(
            f"{source_ref}: declared media kind {kind!r} conflicts with MIME {mime_type!r}"
        )
    valid = (
        _valid_image(payload)
        if kind == "image"
        else _valid_audio(payload, mime_type)
        if kind == "audio"
        else _valid_video(payload, mime_type)
    )
    if not valid:
        raise ValueError(f"{source_ref}: corrupt or unsupported {kind} media ({mime_type})")


def _valid_image(payload: bytes) -> bool:
    return (
        payload.startswith(b"\x89PNG\r\n\x1a\n")
        or payload.startswith(b"\xff\xd8\xff")
        or payload[:6] in {b"GIF87a", b"GIF89a"}
        or payload.startswith(b"RIFF") and payload[8:12] == b"WEBP"
    )


def _valid_audio(payload: bytes, mime_type: str) -> bool:
    if mime_type in {"audio/wav", "audio/x-wav", "audio/wave"}:
        try:
            with wave.open(io.BytesIO(payload)) as stream:
                return stream.getnchannels() > 0 and stream.getframerate() > 0
        except (EOFError, wave.Error):
            return False
    return (
        payload.startswith(b"ID3")
        or payload.startswith(b"OggS")
        or payload.startswith(b"fLaC")
        or payload[4:8] == b"ftyp"
    )


def _valid_video(payload: bytes, _mime_type: str) -> bool:
    return payload[4:8] == b"ftyp" or payload.startswith(b"\x1aE\xdf\xa3")
