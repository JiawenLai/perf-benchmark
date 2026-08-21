"""Shared strict configuration and factory support for official Protocol Plugins."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.config.models import ApiKeyWeight, TargetConfig
from perf_benchmark.plugin_catalog import PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class OfficialProtocolConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str
    model: str = ""
    endpoint: str
    stream: bool = True
    timeout_s: float = Field(default=21600, gt=0)
    api_key_strategy: Literal["round-robin", "random"] = "round-robin"
    api_key_weights: tuple[ApiKeyWeight, ...] | None = None
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)


class ProtocolPluginFactory:
    def __init__(self, protocol_type: type, *, fixed_stream: bool | None = None) -> None:
        self._protocol_type = protocol_type
        self._fixed_stream = fixed_stream

    def __call__(
        self, config: OfficialProtocolConfig, _context: DefinitionCompileContext
    ) -> TargetConfig:
        protocol = self._protocol_type(
            endpoint=config.endpoint,
            stream=config.stream if self._fixed_stream is None else self._fixed_stream,
            timeout_s=config.timeout_s,
            api_key_strategy=config.api_key_strategy,
            api_key_weights=config.api_key_weights,
        )
        return TargetConfig(
            base_url=config.base_url,
            model=config.model,
            protocol=protocol,
            extra_headers=config.extra_headers,
            extra_body=config.extra_body,
        )


def protocol_descriptor(
    plugin: str, config_schema: type[BaseModel], factory: object, source: str
) -> PluginDescriptor:
    return PluginDescriptor(
        plugin=plugin,
        version="1",
        scope="run",
        config_schema=config_schema,
        provides=("protocol",),
        factory=factory,
        source=source,
    )


__all__ = ["OfficialProtocolConfig", "ProtocolPluginFactory", "protocol_descriptor"]
