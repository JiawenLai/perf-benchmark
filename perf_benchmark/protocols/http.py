from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


class ProtocolDecodeError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class MultipartFile:
    field_name: str
    path: Path
    filename: str
    content_type: str


@dataclass(frozen=True, slots=True)
class MultipartBody:
    fields: Mapping[str, str]
    files: tuple[MultipartFile, ...]


@dataclass(frozen=True, slots=True)
class HttpRequest:
    url: str
    headers: Mapping[str, str]
    json_body: Mapping[str, Any] | None = None
    multipart_body: MultipartBody | None = None

    def __post_init__(self) -> None:
        if (self.json_body is None) == (self.multipart_body is None):
            raise ValueError("HTTP request requires exactly one body")


@dataclass(frozen=True, slots=True)
class HttpResponseChunk:
    data: bytes
    received_offset_ns: int
