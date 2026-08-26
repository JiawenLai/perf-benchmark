"""OpenAI Multimodal Protocol Plugin."""

from perf_benchmark.config.models import OpenAIMultimodalProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import OpenAIChatClient, OpenAIChatEncoder, OpenAIChatTarget


class MultimodalProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MultimodalProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIMultimodalProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAIChatClient, OpenAIChatTarget, True, frozenset(OpenAIChatEncoder._RESERVED_BODY),
            protocol_capabilities("chat", streaming=True, media=media("image", "audio", "video")),
        ))


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-multimodal",
    MultimodalProtocolConfig,
    MultimodalProtocolFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
