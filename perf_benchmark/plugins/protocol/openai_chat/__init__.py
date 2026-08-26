"""OpenAI Chat Protocol Plugin for the independent Plugin vertical slice."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.config.models import (
    ApiKeyWeight,
    OpenAIChatProtocolPluginConfig,
)
from perf_benchmark.plugins.protocol.common import (
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.protocol.openai_chat.runtime import OpenAIChatClient, OpenAIChatEncoder, OpenAIChatTarget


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
    ):
        protocol = OpenAIChatProtocolPluginConfig(
            endpoint=config.endpoint,
            stream=config.stream,
            timeout_s=config.timeout_s,
            api_key_strategy=config.api_key_strategy,
            api_key_weights=config.api_key_weights,
        )
        runtime = ProtocolRuntimeDefinition(
            OpenAIChatClient,
            OpenAIChatTarget,
            True,
            frozenset(OpenAIChatEncoder._RESERVED_BODY),
            protocol_capabilities("chat", streaming=True, media=media("image")),
        )
        from perf_benchmark.plugins.protocol.common import ProtocolPluginFactory

        return ProtocolPluginFactory(type(protocol), runtime)(config, _context)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-chat", OpenAIChatPluginConfig, OpenAIChatPluginFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
