"""OpenAI Responses Protocol Plugin."""

from perf_benchmark.config.models import OpenAIResponsesProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.openai_responses.runtime import (
    OpenAIResponsesClient,
    OpenAIResponsesEncoder,
    OpenAIResponsesTarget,
)


class ResponsesProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/responses"


class ResponsesProtocolPlugin(ProtocolPlugin):
    plugin = "openai-responses"
    config_schema = ResponsesProtocolConfig
    protocol_type = OpenAIResponsesProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIResponsesClient,
        OpenAIResponsesTarget,
        True,
        frozenset(OpenAIResponsesEncoder._RESERVED),
        protocol_capabilities("chat", streaming=True, media=media("image")),
    )


PLUGIN = ResponsesProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
ResponsesProtocolFactory = ResponsesProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
