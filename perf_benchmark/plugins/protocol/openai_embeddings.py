"""OpenAI Embeddings Protocol Plugin."""

from typing import Literal

from perf_benchmark.config.models import OpenAIEmbeddingsProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class EmbeddingsProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/embeddings"
    stream: Literal[False] = False


class EmbeddingsProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIEmbeddingsProtocolPluginConfig, fixed_stream=False)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-embeddings",
    EmbeddingsProtocolConfig,
    EmbeddingsProtocolFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
