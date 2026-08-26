"""OpenAI Audio Protocol Plugin."""

from perf_benchmark.config.models import OpenAIAudioProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
    protocol_descriptor,
)
from perf_benchmark.plugins.protocol.openai_audio.runtime import OpenAIAudioClient, OpenAIAudioEncoder, OpenAIAudioTarget


class AudioProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/audio/transcriptions"


class AudioProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIAudioProtocolPluginConfig, ProtocolRuntimeDefinition(
            OpenAIAudioClient, OpenAIAudioTarget, True, frozenset(OpenAIAudioEncoder._RESERVED),
            protocol_capabilities("audio", streaming=True, media=media("audio", placement="model-input", mixed=False)),
        ))


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-audio", AudioProtocolConfig, AudioProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
