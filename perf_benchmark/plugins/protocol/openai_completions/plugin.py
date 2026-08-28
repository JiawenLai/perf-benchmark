"""OpenAI Completions Protocol Plugin."""

from perf_benchmark.config.models import OpenAICompletionsProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.openai_completions.runtime import (
    OpenAICompletionClient,
    OpenAICompletionEncoder,
    OpenAICompletionTarget,
)


class CompletionsProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/completions"


class CompletionsProtocolPlugin(ProtocolPlugin):
    plugin = "openai-completions"
    config_schema = CompletionsProtocolConfig
    protocol_type = OpenAICompletionsProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAICompletionClient,
        OpenAICompletionTarget,
        True,
        frozenset(OpenAICompletionEncoder._RESERVED),
        protocol_capabilities("completion", streaming=True, media=no_media()),
    )


PLUGIN = CompletionsProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
CompletionsProtocolFactory = CompletionsProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
