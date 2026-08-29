"""OpenAI Chat Protocol Plugin for the independent Plugin vertical slice."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.config.models import (
    ApiKeyWeight,
    OpenAIChatProtocolPluginConfig,
)
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.openai_chat.runtime import OpenAIChatEncoder, OpenAIChatClient, OpenAIChatTarget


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


class OpenAIChatProtocolPlugin(ProtocolPlugin):
    plugin = "openai-chat"
    config_schema = OpenAIChatPluginConfig
    protocol_type = OpenAIChatProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIChatClient,
        OpenAIChatTarget,
        True,
        frozenset(OpenAIChatEncoder._RESERVED_BODY),
        protocol_capabilities("chat", streaming=True, media=media("image")),
    )


PLUGIN = OpenAIChatProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
OpenAIChatPluginFactory = OpenAIChatProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
