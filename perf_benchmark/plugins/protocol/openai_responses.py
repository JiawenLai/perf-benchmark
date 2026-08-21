"""OpenAI Responses Protocol Plugin."""

from perf_benchmark.config.models import OpenAIResponsesProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class ResponsesProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/responses"


class ResponsesProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIResponsesProtocolPluginConfig)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-responses", ResponsesProtocolConfig, ResponsesProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
