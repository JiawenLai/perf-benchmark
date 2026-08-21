from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Protocol
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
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


REQUEST_MIDDLEWARES = PluginRegistry("request-middleware")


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
        if "authorization" in headers and self.api_key and self.api_key_selector is None:
            raise ValueError("extra headers must not override Authorization")
        if self.request_id_header and self.request_id_header.lower() in headers:
            raise ValueError("extra headers must not override the request ID header")

    def apply(self, request: HttpRequest, spec: RequestSpec) -> HttpRequest:
        extras = dict(self.extra_headers)
        result = {**request.headers, **extras}
        api_key = self.api_key
        selected_slot = 0 if api_key else None
        if self.api_key_selector is not None:
            api_key, selected_slot = self.api_key_selector.select(
                spec.logical_request_ordinal, spec.request_id
            )
        if api_key:
            result = {
                key: value for key, value in result.items() if key.lower() != "authorization"
            }
            result["Authorization"] = f"Bearer {api_key}"
        if request.json_body is not None:
            result["Content-Type"] = "application/json"
        if self.request_id_header:
            result[self.request_id_header] = spec.request_id
        return replace(request, headers=result, api_key_slot=selected_slot)

    def with_api_key(self, api_key: str) -> "RequestHeaderMiddleware":
        return replace(self, api_key=api_key)

    def with_api_key_selector(self, selector: ApiKeySelector) -> "RequestHeaderMiddleware":
        return replace(self, api_key_selector=selector, api_key="")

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
    lambda target, _timeout_s, request_id_header, api_key=None, api_key_selector=None: RequestHeaderMiddleware(
        getattr(target, "api_key", "") if api_key is None else api_key,
        tuple(sorted(target.extra_headers.items())),
        request_id_header or getattr(target, "request_id_header", None),
        api_key_selector,
    ),
)
REQUEST_MIDDLEWARES.register(
    "timeout",
    lambda _target, timeout_s, _request_id_header, _api_key=None, _api_key_selector=None: TimeoutMiddleware(timeout_s),
)


def build_request_middlewares(
    target,
    timeout_s: float,
    request_id_header: str | None = None,
    api_key: str | None = None,
    api_key_selector: ApiKeySelector | None = None,
) -> tuple[RequestMiddleware, ...]:
    return tuple(
        REQUEST_MIDDLEWARES.resolve(name).factory(
            target, timeout_s, request_id_header, api_key, api_key_selector
        )
        for name in ("request-headers", "timeout")
    )


def configured_request_middleware_bindings(
    target, request_id_header: str | None = None
) -> tuple[PluginBinding, ...]:
    bindings = []
    for order, configured in enumerate(target.middlewares):
        middleware = REQUEST_MIDDLEWARES.resolve(configured.kind).factory(
            target, target.protocol.timeout_s, request_id_header, ""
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


def json_request(target, body, reserved) -> HttpRequest:
    conflicting = reserved.intersection(target.extra_body)
    if conflicting:
        raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
    body.update(target.extra_body)
    return HttpRequest(f"{target.base_url.rstrip('/')}/{target.endpoint.lstrip('/')}", {}, body)
