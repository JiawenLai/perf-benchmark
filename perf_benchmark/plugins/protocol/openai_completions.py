"""OpenAI Completions Protocol Plugin."""

from perf_benchmark.config.models import OpenAICompletionsProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class CompletionsProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/completions"


class CompletionsProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAICompletionsProtocolPluginConfig)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-completions",
    CompletionsProtocolConfig,
    CompletionsProtocolFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
