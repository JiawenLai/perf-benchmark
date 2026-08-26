"""KTS Protocol Plugin."""

from perf_benchmark.config.models import KtsProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import OpenAIChatClient, OpenAIChatEncoder, OpenAIChatTarget


class KtsProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class KtsProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(KtsProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAIChatClient, OpenAIChatTarget, True, frozenset(OpenAIChatEncoder._RESERVED_BODY),
            protocol_capabilities("chat", streaming=True, media=no_media()),
        ))


DESCRIPTOR = protocol_descriptor("builtin/kts", KtsProtocolConfig, KtsProtocolFactory(), __name__)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
