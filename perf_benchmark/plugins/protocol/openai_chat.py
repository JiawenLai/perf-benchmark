"""OpenAI Chat Protocol Plugin for the independent Plugin vertical slice."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.config.models import ApiKeyWeight, OpenAIChatProtocolPluginConfig, TargetConfig
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class OpenAIChatPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str
    model: str = ""
    endpoint: str = "/v1/chat/completions"
    stream: bool = True
    timeout_s: float = Field(default=21600, gt=0)
    api_key_strategy: Literal["round-robin", "random"] = "round-robin"
    api_key_weights: tuple[ApiKeyWeight, ...] | None = None
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)


class OpenAIChatPluginFactory:
    """Compile one complete OpenAI Chat wire capability for the Chassis."""

    def __call__(
        self,
        config: OpenAIChatPluginConfig,
        _context: DefinitionCompileContext,
    ) -> TargetConfig:
        protocol_values = {
            "endpoint": config.endpoint,
            "stream": config.stream,
            "timeout_s": config.timeout_s,
        }
        if "api_key_strategy" in config.model_fields_set:
            protocol_values["api_key_strategy"] = config.api_key_strategy
        if "api_key_weights" in config.model_fields_set:
            protocol_values["api_key_weights"] = config.api_key_weights
        protocol = OpenAIChatProtocolPluginConfig(
            **protocol_values,
        )
        return TargetConfig(
            base_url=config.base_url,
            model=config.model,
            protocol=protocol,
            extra_headers=config.extra_headers,
            extra_body=config.extra_body,
        )


DESCRIPTOR = PluginDescriptor(
    plugin="builtin/openai-chat",
    version="1",
    scope="run",
    config_schema=OpenAIChatPluginConfig,
    provides=("protocol",),
    factory=OpenAIChatPluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "OpenAIChatPluginConfig",
    "OpenAIChatPluginFactory",
    "register",
]
