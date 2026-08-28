"""OpenAI Embeddings Protocol Plugin."""

from typing import Literal

from perf_benchmark.config.models import OpenAIEmbeddingsProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.openai_embeddings.runtime import (
    OpenAIEmbeddingClient,
    OpenAIEmbeddingTarget,
)


class EmbeddingsProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/embeddings"
    stream: Literal[False] = False


class EmbeddingsProtocolPlugin(ProtocolPlugin):
    plugin = "openai-embeddings"
    config_schema = EmbeddingsProtocolConfig
    protocol_type = OpenAIEmbeddingsProtocolPluginConfig
    fixed_stream = False
    runtime = ProtocolRuntimeDefinition(
        OpenAIEmbeddingClient,
        OpenAIEmbeddingTarget,
        False,
        frozenset(("model", "input", "truncate_prompt_tokens")),
        protocol_capabilities("embedding", streaming=False, media=no_media()),
    )


PLUGIN = EmbeddingsProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
EmbeddingsProtocolFactory = EmbeddingsProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
