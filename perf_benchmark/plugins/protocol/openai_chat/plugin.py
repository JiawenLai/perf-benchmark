"""OpenAI Chat Protocol Plugin for the independent Plugin vertical slice."""

from __future__ import annotations

from perf_benchmark.config.models import OpenAIChatProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.openai_chat.runtime import (
    OpenAIChatEncoder,
    OpenAIChatClient,
    OpenAIChatTarget,
)


class OpenAIChatPluginConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class OpenAIChatProtocolPlugin(ProtocolPlugin):
    plugin = "openai-chat"
    config_model = OpenAIChatPluginConfig
    protocol_type = OpenAIChatProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIChatClient,
        OpenAIChatTarget,
        True,
        frozenset(OpenAIChatEncoder._RESERVED_BODY),
        protocol_capabilities("chat", streaming=True, media=media("image")),
    )


PLUGIN = OpenAIChatProtocolPlugin()
SPEC = PLUGIN.spec()
OpenAIChatPluginFactory = OpenAIChatProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
