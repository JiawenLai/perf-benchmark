"""Shared strict configuration and factory support for Plugin Protocol helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.config.models import (
    ApiKeyWeight,
    FirstOutputObserverPluginConfig,
    PrometheusCountersDiagnosticsConfig,
    RequestHeadersMiddlewarePluginConfig,
    RequestMiddlewarePluginConfig,
    ResponseObserverPluginConfig,
    TargetConfig,
    TimeoutMiddlewarePluginConfig,
)
from perf_benchmark.plugins.host.registry import PluginSpec
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, ProtocolProvider
from perf_benchmark.protocols.api_keys import ApiKeySelector
from perf_benchmark.protocols.http import (
    RequestHeaderMiddleware,
    configured_request_middleware_bindings,
)


class ProtocolConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str
    model: str = ""
    endpoint: str
    stream: bool = True
    timeout_s: float = Field(default=21600, gt=0)
    api_key_strategy: Literal["round-robin", "random"] = "round-robin"
    api_key_weights: tuple[ApiKeyWeight, ...] | None = None
    middlewares: tuple[RequestMiddlewarePluginConfig, ...] = Field(
        default_factory=lambda: (
            RequestHeadersMiddlewarePluginConfig(),
            TimeoutMiddlewarePluginConfig(),
        )
    )
    observers: tuple[ResponseObserverPluginConfig, ...] = Field(
        default_factory=lambda: (FirstOutputObserverPluginConfig(),)
    )
    server_diagnostics: tuple[PrometheusCountersDiagnosticsConfig, ...] = ()
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProtocolRuntimeDefinition:
    client_type: type
    target_type: type
    supports_stream: bool
    reserved_body_fields: frozenset[str]
    capabilities: Mapping[str, object]
    target_overrides: tuple[tuple[str, object], ...] = ()


def protocol_capabilities(
    input_kind: str, *, streaming: bool, media: Mapping[str, object]
) -> Mapping[str, object]:
    return {
        "input_kinds": (input_kind,),
        "streaming": "optional" if streaming else "unsupported",
        "output_chunks": streaming,
        "media": media,
        "record_controls": (),
    }


def no_media() -> Mapping[str, object]:
    return {
        "kinds": (),
        "placements": (),
        "max_item_bytes": 0,
        "max_aggregate_bytes": 0,
        "max_items": 0,
        "max_items_per_request": 0,
        "mixed_kinds": False,
    }


def media(
    *kinds: str, placement: str = "message-content", mixed: bool = True
) -> Mapping[str, object]:
    return {
        "kinds": kinds,
        "placements": (placement,),
        "max_item_bytes": 20 * 1024 * 1024,
        "max_aggregate_bytes": 256 * 1024 * 1024,
        "max_items": 4096,
        "max_items_per_request": 16,
        "mixed_kinds": mixed,
    }


class ProtocolPluginFactory:
    """Chassis compile helper used by ProtocolPlugin.create()."""

    def __init__(
        self,
        protocol_type: type,
        runtime: ProtocolRuntimeDefinition,
        *,
        fixed_stream: bool | None = None,
    ) -> None:
        self._protocol_type = protocol_type
        self._runtime = runtime
        self._fixed_stream = fixed_stream

    def __call__(
        self, config: ProtocolConfig, _context: DefinitionCompileContext
    ) -> ProtocolProvider:
        protocol = self._protocol_type(
            endpoint=config.endpoint,
            stream=config.stream if self._fixed_stream is None else self._fixed_stream,
            timeout_s=config.timeout_s,
            api_key_strategy=config.api_key_strategy,
            api_key_weights=config.api_key_weights,
        )
        target = TargetConfig(
            base_url=config.base_url,
            model=config.model,
            protocol=protocol,
            middlewares=config.middlewares,
            observers=config.observers,
            server_diagnostics=config.server_diagnostics,
            extra_headers=config.extra_headers,
            extra_body=config.extra_body,
        )
        if conflicting := self._runtime.reserved_body_fields.intersection(target.extra_body):
            raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
        request_id_header = dict(self._runtime.target_overrides).get("request_id_header")
        if request_id_header and request_id_header.lower() in {
            key.lower() for key in target.extra_headers
        }:
            raise ValueError("extra headers must not override the request ID header")
        return ProtocolProvider(
            target,
            self._runtime.capabilities,
            self._build_client,
            getattr(self._runtime.client_type.encoder_type, "validate_input", None),
        )

    def _build_client(
        self,
        target: TargetConfig,
        *,
        max_connections: int,
        api_key: str,
        api_key_selector: ApiKeySelector | None,
    ):
        common = {
            "base_url": target.base_url,
            "endpoint": target.protocol.endpoint,
            "model": target.model,
            "api_key": api_key,
            "extra_headers": target.extra_headers,
            "extra_body": target.extra_body,
        }
        if self._runtime.supports_stream:
            common["stream"] = target.protocol.stream
        common.update(self._runtime.target_overrides)
        request_id_header = dict(self._runtime.target_overrides).get("request_id_header")
        middlewares = tuple(
            item.provider
            for item in configured_request_middleware_bindings(target, request_id_header)
        )
        runtime_middlewares = tuple(
            middleware.with_api_key_selector(api_key_selector).with_api_key(api_key)
            if isinstance(middleware, RequestHeaderMiddleware)
            else middleware
            for middleware in middlewares
        )
        return self._runtime.client_type(
            self._runtime.target_type(**common),
            timeout_s=target.protocol.timeout_s,
            max_connections=max_connections,
            middlewares=runtime_middlewares,
        )


def protocol_spec(
    plugin: str, config_model: type[BaseModel], factory: object, source: str
) -> PluginSpec:
    return PluginSpec(
        name=plugin,
        kind="protocol",
        version="1",
        config_model=config_model,
        factory=factory,
        source=source,
    )


__all__ = [
    "ProtocolConfig",
    "ProtocolPluginFactory",
    "ProtocolRuntimeDefinition",
    "media",
    "no_media",
    "protocol_capabilities",
    "protocol_spec",
]
