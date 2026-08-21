"""Mistral Chat Protocol Plugin."""

from perf_benchmark.config.models import MistralChatProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class MistralChatProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MistralChatProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(MistralChatProtocolPluginConfig)


DESCRIPTOR = protocol_descriptor(
    "builtin/mistral-chat", MistralChatProtocolConfig, MistralChatProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
