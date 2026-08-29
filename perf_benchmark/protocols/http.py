from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Protocol
from perf_benchmark.plugins.host.activation import PluginActivation
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.core.errors import ProtocolError
from perf_benchmark.protocols.api_keys import ApiKeySelector


class ProtocolDecodeError(ProtocolError, ValueError):
    default_code = "protocol_decode_error"


@dataclass(frozen=True, slots=True)
class MultipartFile:
    field_name: str
    path: Path | None
    filename: str
    content_type: str
    data: bytes | None = None

    def __post_init__(self) -> None:
        if (self.path is None) == (self.data is None):
            raise ValueError("multipart file requires exactly one of path or prepared data")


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
    api_key_slot: int | None = None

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


@dataclass(frozen=True, slots=True)
class RequestHeaderMiddleware:
    api_key: str
    extra_headers: tuple[tuple[str, str], ...]
    request_id_header: str | None = None
    api_key_selector: ApiKeySelector | None = None
    name = "request-headers"
    version = "1"

    def __post_init__(self) -> None:
        extras = dict(self.extra_headers)
        headers = {key.lower(): key for key in extras}
        if self.request_id_header and self.request_id_header.lower() in headers:
            raise ValueError("extra headers must not override the request ID header")

    def apply(self, request: HttpRequest, spec: RequestSpec) -> HttpRequest:
        extras = dict(self.extra_headers)
        result = {**request.headers, **extras}
        api_key = self.api_key
        slot = 0 if api_key else None
        if self.api_key_selector is not None:
            slot = self.api_key_selector.slot(spec.request_id, spec.logical_request_ordinal)
            api_key = self.api_key_selector.select(spec.request_id, spec.logical_request_ordinal)
        if api_key:
            result = {key: value for key, value in result.items() if key.lower() != "authorization"}
            result["Authorization"] = f"Bearer {api_key}"
        if request.json_body is not None:
            result["Content-Type"] = "application/json"
        if self.request_id_header:
            result[self.request_id_header] = spec.request_id
        return replace(request, headers=result, api_key_slot=slot)

    def with_api_key(self, api_key: str) -> "RequestHeaderMiddleware":
        return replace(self, api_key=api_key)

    def with_api_key_selector(self, selector: ApiKeySelector | None) -> "RequestHeaderMiddleware":
        return replace(self, api_key_selector=selector)

    def manifest(self) -> dict[str, Any]:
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

    def apply(self, request: HttpRequest, spec: RequestSpec) -> HttpRequest:
        return replace(request, timeout_s=self.timeout_s)

    def manifest(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "config": {"timeout_s": self.timeout_s}}


_REQUEST_MIDDLEWARE_FACTORIES = {
    "request-headers": lambda target, timeout_s, request_id_header, api_key=None, api_key_selector=None: (
        RequestHeaderMiddleware(
            getattr(target, "api_key", "") if api_key is None else api_key,
            tuple(sorted(target.extra_headers.items())),
            request_id_header or getattr(target, "request_id_header", None),
            api_key_selector,
        )
    ),
    "timeout": lambda target, timeout_s, request_id_header, api_key=None, api_key_selector=None: (
        TimeoutMiddleware(timeout_s)
    ),
}


def _build_request_middleware(
    kind: str,
    target,
    timeout_s: float,
    request_id_header: str | None,
    api_key: str | None = None,
    api_key_selector: ApiKeySelector | None = None,
) -> RequestHeaderMiddleware | TimeoutMiddleware:
    factory = _REQUEST_MIDDLEWARE_FACTORIES.get(kind)
    if factory is None:
        raise ValueError(f"unknown request-middleware {kind!r}")
    return factory(target, timeout_s, request_id_header, api_key, api_key_selector)


def build_request_middlewares(
    target,
    timeout_s: float,
    request_id_header: str | None = None,
    api_key: str | None = None,
    api_key_selector: ApiKeySelector | None = None,
) -> tuple[RequestMiddleware, ...]:
    return tuple(
        _build_request_middleware(
            name, target, timeout_s, request_id_header, api_key, api_key_selector
        )
        for name in ("request-headers", "timeout")
    )


def configured_request_middleware_bindings(
    target, request_id_header: str | None = None
) -> tuple[PluginActivation, ...]:
    bindings = []
    for order, configured in enumerate(target.middlewares):
        middleware = _build_request_middleware(
            configured.kind, target, target.protocol.timeout_s, request_id_header, ""
        )
        manifest = middleware.manifest()
        bindings.append(
            PluginActivation(
                name=configured.kind,
                plugin=configured.kind,
                version=str(manifest["version"]),
                scope="execution",
                config=dict(manifest["config"]),
                criticality="hot-path",
                provides=("request-middleware",),
                factory=middleware,
                order=order,
            )
        )
    return tuple(bindings)


def apply_request_middlewares(
    request: HttpRequest, spec: RequestSpec, middlewares: tuple[RequestMiddleware, ...]
) -> HttpRequest:
    for middleware in middlewares:
        request = middleware.apply(request, spec)
    return request


def json_request(target, body, reserved) -> HttpRequest:
    conflicting = reserved.intersection(target.extra_body)
    if conflicting:
        raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
    body.update(target.extra_body)
    return HttpRequest(f"{target.base_url.rstrip('/')}/{target.endpoint.lstrip('/')}", {}, body)
