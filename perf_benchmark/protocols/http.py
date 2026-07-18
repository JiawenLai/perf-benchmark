from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


class ProtocolDecodeError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class HttpRequest:
    url: str
    headers: Mapping[str, str]
    json_body: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class HttpResponseChunk:
    data: bytes
    received_offset_ns: int
