"""OpenAI Multimodal Protocol Plugin."""

from perf_benchmark.config.models import OpenAIMultimodalProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import (
    OpenAIChatClient,
    OpenAIChatEncoder,
    OpenAIChatTarget,
)


class MultimodalProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MultimodalProtocolPlugin(ProtocolPlugin):
    plugin = "openai-multimodal"
    config_schema = MultimodalProtocolConfig
    protocol_type = OpenAIMultimodalProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIChatClient,
        OpenAIChatTarget,
        True,
        frozenset(OpenAIChatEncoder._RESERVED_BODY),
        protocol_capabilities("chat", streaming=True, media=media("image", "audio", "video")),
    )


PLUGIN = MultimodalProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
MultimodalProtocolFactory = MultimodalProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
