"""MindIE Protocol Plugin."""

from perf_benchmark.config.models import MindIEProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import OpenAIChatClient, OpenAIChatEncoder, OpenAIChatTarget


class MindIEProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MindIEProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(MindIEProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAIChatClient, OpenAIChatTarget, True, frozenset(OpenAIChatEncoder._RESERVED_BODY),
            protocol_capabilities("chat", streaming=True, media=no_media()),
            (("request_id_header", "x-request-id"),),
        ))


DESCRIPTOR = protocol_descriptor(
    "builtin/mindie", MindIEProtocolConfig, MindIEProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
