"""KTS Protocol Plugin."""

from perf_benchmark.config.models import KtsProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import (
    OpenAIChatClient,
    OpenAIChatEncoder,
    OpenAIChatTarget,
)


class KtsProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class KtsProtocolPlugin(ProtocolPlugin):
    plugin = "kts"
    config_schema = KtsProtocolConfig
    protocol_type = KtsProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIChatClient,
        OpenAIChatTarget,
        True,
        frozenset(OpenAIChatEncoder._RESERVED_BODY),
        protocol_capabilities("chat", streaming=True, media=no_media()),
    )


PLUGIN = KtsProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
KtsProtocolFactory = KtsProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
