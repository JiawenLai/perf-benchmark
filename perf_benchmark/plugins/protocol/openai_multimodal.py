"""OpenAI Multimodal Protocol Plugin."""

from perf_benchmark.config.models import OpenAIMultimodalProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class MultimodalProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MultimodalProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIMultimodalProtocolPluginConfig)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-multimodal",
    MultimodalProtocolConfig,
    MultimodalProtocolFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
