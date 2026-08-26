"""OpenAI Completions Protocol Plugin."""

from perf_benchmark.config.models import OpenAICompletionsProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.openai_completions.runtime import (
    OpenAICompletionClient,
    OpenAICompletionEncoder,
    OpenAICompletionTarget,
)


class CompletionsProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/completions"


class CompletionsProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAICompletionsProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAICompletionClient, OpenAICompletionTarget, True,
            frozenset(OpenAICompletionEncoder._RESERVED),
            protocol_capabilities("completion", streaming=True, media=no_media()),
        ))


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-completions",
    CompletionsProtocolConfig,
    CompletionsProtocolFactory(),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
