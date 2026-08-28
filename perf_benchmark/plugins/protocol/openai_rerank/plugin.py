"""OpenAI Rerank Protocol Plugin."""

from typing import Literal

from perf_benchmark.config.models import OpenAIRerankProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.openai_rerank.runtime import (
    OpenAIRerankClient,
    OpenAIRerankTarget,
)


class RerankProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/rerank"
    stream: Literal[False] = False


class RerankProtocolPlugin(ProtocolPlugin):
    plugin = "openai-rerank"
    config_schema = RerankProtocolConfig
    protocol_type = OpenAIRerankProtocolPluginConfig
    fixed_stream = False
    runtime = ProtocolRuntimeDefinition(
        OpenAIRerankClient,
        OpenAIRerankTarget,
        False,
        frozenset(("model", "query", "documents", "truncate_prompt_tokens")),
        protocol_capabilities("rerank", streaming=False, media=no_media()),
    )


PLUGIN = RerankProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
RerankProtocolFactory = RerankProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
