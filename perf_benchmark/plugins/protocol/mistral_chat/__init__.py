"""Mistral Chat Protocol Plugin."""

from perf_benchmark.config.models import MistralChatProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    no_media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import OpenAIChatClient, OpenAIChatEncoder, OpenAIChatTarget


class MistralChatProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MistralChatProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(MistralChatProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAIChatClient, OpenAIChatTarget, True, frozenset(OpenAIChatEncoder._RESERVED_BODY),
            protocol_capabilities("chat", streaming=True, media=no_media()),
        ))


DESCRIPTOR = protocol_descriptor(
    "builtin/mistral-chat", MistralChatProtocolConfig, MistralChatProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
