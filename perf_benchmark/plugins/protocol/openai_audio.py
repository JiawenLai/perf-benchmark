"""OpenAI Audio Protocol Plugin."""

from perf_benchmark.config.models import OpenAIAudioProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class AudioProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/audio/transcriptions"


class AudioProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIAudioProtocolPluginConfig)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-audio", AudioProtocolConfig, AudioProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
