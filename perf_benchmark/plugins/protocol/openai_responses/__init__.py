"""OpenAI Responses Protocol Plugin."""

from perf_benchmark.config.models import OpenAIResponsesProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.openai_responses.runtime import (
    OpenAIResponsesClient,
    OpenAIResponsesEncoder,
    OpenAIResponsesTarget,
)


class ResponsesProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/responses"


class ResponsesProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(
            OpenAIResponsesProtocolPluginConfig,
            ProtocolRuntimeDefinition(
                OpenAIResponsesClient, OpenAIResponsesTarget, True,
                frozenset(OpenAIResponsesEncoder._RESERVED),
                protocol_capabilities("chat", streaming=True, media=media("image")),
            ),
        )


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-responses", ResponsesProtocolConfig, ResponsesProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
