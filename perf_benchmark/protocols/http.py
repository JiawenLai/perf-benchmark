from __future__ import annotations
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Protocol
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.core.runtime import RequestSpec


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
    timeout_s: float | None = None

    def __post_init__(self) -> None:
        if (self.json_body is None) == (self.multipart_body is None):
            raise ValueError("HTTP request requires exactly one body")


@dataclass(frozen=True, slots=True)
class HttpResponseChunk:
    data: bytes
    received_offset_ns: int


class RequestMiddleware(Protocol):
    name: str
    version: str

    def apply(self, request: HttpRequest, spec: RequestSpec) -> HttpRequest: ...


REQUEST_MIDDLEWARES = PluginRegistry("request-middleware")


@dataclass(frozen=True, slots=True)
class RequestHeaderMiddleware:
    api_key: str
    extra_headers: tuple[tuple[str, str], ...]
    request_id_header: str | None = None
    name = "request-headers"
    version = "1"

    def apply(self, request: HttpRequest, spec: RequestSpec) -> HttpRequest:
        extras = dict(self.extra_headers)
        headers = {key.lower(): key for key in extras}
        if "authorization" in headers:
            raise ValueError("extra headers must not override Authorization")
        if self.request_id_header and self.request_id_header.lower() in headers:
            raise ValueError("extra headers must not override the request ID header")
        result = {**request.headers, **extras, "Authorization": f"Bearer {self.api_key}"}
        if request.json_body is not None:
            result["Content-Type"] = "application/json"
        if self.request_id_header:
            result[self.request_id_header] = spec.request_id
        return replace(request, headers=result)

    def manifest(self) -> dict[str, object]:
        return {
            "name": self.name,
            "version": self.version,
            "config": {
                "header_names": sorted(key for key, _ in self.extra_headers),
                "request_id_header": self.request_id_header,
            },
        }


@dataclass(frozen=True, slots=True)
class TimeoutMiddleware:
    timeout_s: float
    name = "timeout"
    version = "1"

    def __post_init__(self) -> None:
        if self.timeout_s <= 0:
            raise ValueError("timeout_s must be positive")

    def apply(self, request: HttpRequest, _spec: RequestSpec) -> HttpRequest:
        return replace(request, timeout_s=self.timeout_s)

    def manifest(self) -> dict[str, object]:
        return {"name": self.name, "version": self.version, "config": {"timeout_s": self.timeout_s}}


REQUEST_MIDDLEWARES.register(
    "request-headers",
    lambda target, _timeout_s, request_id_header: RequestHeaderMiddleware(
        (
            target.api_key.get_secret_value()
            if hasattr(target.api_key, "get_secret_value")
            else str(target.api_key)
        ),
        tuple(sorted(target.extra_headers.items())),
        request_id_header or getattr(target, "request_id_header", None),
    ),
)
REQUEST_MIDDLEWARES.register(
    "timeout",
    lambda _target, timeout_s, _request_id_header: TimeoutMiddleware(timeout_s),
)


def build_request_middlewares(
    target, timeout_s: float, request_id_header: str | None = None
) -> tuple[RequestMiddleware, ...]:
    return tuple(
        REQUEST_MIDDLEWARES.resolve(name).factory(target, timeout_s, request_id_header)
        for name in ("request-headers", "timeout")
    )


def configured_request_middleware_bindings(
    target, request_id_header: str | None = None
) -> tuple[PluginBinding, ...]:
    bindings = []
    for order, configured in enumerate(target.middlewares):
        middleware = REQUEST_MIDDLEWARES.resolve(configured.kind).factory(
            target, target.protocol.timeout_s, request_id_header
        )
        manifest = middleware.manifest()
        bindings.append(
            PluginBinding(
                category="request-middleware",
                name=configured.kind,
                version=str(manifest["version"]),
                config=dict(manifest["config"]),
                order=order,
                criticality="hot-path",
                factory=middleware,
            )
        )
    return tuple(bindings)


def apply_request_middlewares(
    request: HttpRequest, spec: RequestSpec, middlewares: tuple[RequestMiddleware, ...]
) -> HttpRequest:
    for middleware in middlewares:
        request = middleware.apply(request, spec)
    return request


def request_middleware_manifest(
    target, timeout_s: float, request_id_header: str | None = None
) -> list[dict[str, object]]:
    return [
        item.manifest() for item in build_request_middlewares(target, timeout_s, request_id_header)
    ]


def json_request(target, body, reserved) -> HttpRequest:
    conflicting = reserved.intersection(target.extra_body)
    if conflicting:
        raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
    body.update(target.extra_body)
    return HttpRequest(f"{target.base_url.rstrip('/')}/{target.endpoint.lstrip('/')}", {}, body)
