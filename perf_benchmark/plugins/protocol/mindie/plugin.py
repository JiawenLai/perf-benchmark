"""MindIE Protocol Plugin."""

from perf_benchmark.config.models import MindIEProtocolPluginConfig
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


class MindIEProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MindIEProtocolPlugin(ProtocolPlugin):
    plugin = "mindie"
    config_schema = MindIEProtocolConfig
    protocol_type = MindIEProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIChatClient,
        OpenAIChatTarget,
        True,
        frozenset(OpenAIChatEncoder._RESERVED_BODY),
        protocol_capabilities("chat", streaming=True, media=no_media()),
        (("request_id_header", "x-request-id"),),
    )


PLUGIN = MindIEProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
MindIEProtocolFactory = MindIEProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
