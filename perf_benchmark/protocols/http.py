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


def authorized_headers(target, *, content_type=None, request_id=None) -> dict[str, str]:
    headers = {key.lower(): key for key in target.extra_headers}
    if "authorization" in headers:
        raise ValueError("extra headers must not override Authorization")
    request_header = getattr(target, "request_id_header", None)
    if request_header and request_header.lower() in headers:
        raise ValueError("extra headers must not override the request ID header")
    result = {"Authorization": f"Bearer {target.api_key}", **target.extra_headers}
    if content_type:
        result["Content-Type"] = content_type
    if request_header:
        result[request_header] = request_id
    return result


def json_request(target, body, reserved, *, request_id=None) -> HttpRequest:
    conflicting = reserved.intersection(target.extra_body)
    if conflicting:
        raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
    body.update(target.extra_body)
    return HttpRequest(
        f"{target.base_url.rstrip('/')}/{target.endpoint.lstrip('/')}",
        authorized_headers(target, content_type="application/json", request_id=request_id),
        body,
    )
