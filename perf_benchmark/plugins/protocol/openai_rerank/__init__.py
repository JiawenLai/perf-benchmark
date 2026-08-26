"""OpenAI Rerank Protocol Plugin."""

from typing import Literal

from perf_benchmark.config.models import OpenAIRerankProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.openai_rerank.runtime import OpenAIRerankClient, OpenAIRerankTarget


class RerankProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/rerank"
    stream: Literal[False] = False


class RerankProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIRerankProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAIRerankClient, OpenAIRerankTarget, False,
            frozenset(("model", "query", "documents", "truncate_prompt_tokens")),
            protocol_capabilities("rerank", streaming=False, media=no_media()),
        ), fixed_stream=False)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-rerank", RerankProtocolConfig, RerankProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
