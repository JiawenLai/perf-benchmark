"""OpenAI Embeddings Protocol Plugin."""

from typing import Literal

from perf_benchmark.config.models import OpenAIEmbeddingsProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.openai_embeddings.runtime import OpenAIEmbeddingClient, OpenAIEmbeddingTarget


class EmbeddingsProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/embeddings"
    stream: Literal[False] = False


class EmbeddingsProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIEmbeddingsProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAIEmbeddingClient, OpenAIEmbeddingTarget, False,
            frozenset(("model", "input", "truncate_prompt_tokens")),
            protocol_capabilities("embedding", streaming=False, media=no_media()),
        ), fixed_stream=False)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-embeddings",
    EmbeddingsProtocolConfig,
    EmbeddingsProtocolFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
