"""Mistral Chat Protocol Plugin."""

from perf_benchmark.config.models import MistralChatProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import (
    OpenAIChatClient,
    OpenAIChatEncoder,
    OpenAIChatTarget,
)


class MistralChatProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MistralChatProtocolPlugin(ProtocolPlugin):
    plugin = "mistral-chat"
    config_schema = MistralChatProtocolConfig
    protocol_type = MistralChatProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIChatClient,
        OpenAIChatTarget,
        True,
        frozenset(OpenAIChatEncoder._RESERVED_BODY),
        protocol_capabilities("chat", streaming=True, media=no_media()),
    )


PLUGIN = MistralChatProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
MistralChatProtocolFactory = MistralChatProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
