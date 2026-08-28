"""OpenAI Audio Protocol Plugin."""

from perf_benchmark.config.models import OpenAIAudioProtocolPluginConfig
from perf_benchmark.plugins.protocol.contract import ProtocolPlugin
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolRuntimeDefinition,
    media,
    protocol_capabilities,
)
from perf_benchmark.plugins.protocol.openai_audio.runtime import (
    OpenAIAudioClient,
    OpenAIAudioEncoder,
    OpenAIAudioTarget,
)


class AudioProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/audio/transcriptions"


class AudioProtocolPlugin(ProtocolPlugin):
    plugin = "openai-audio"
    config_schema = AudioProtocolConfig
    protocol_type = OpenAIAudioProtocolPluginConfig
    runtime = ProtocolRuntimeDefinition(
        OpenAIAudioClient,
        OpenAIAudioTarget,
        True,
        frozenset(OpenAIAudioEncoder._RESERVED),
        protocol_capabilities(
            "audio", streaming=True, media=media("audio", placement="model-input", mixed=False)
        ),
    )


PLUGIN = AudioProtocolPlugin()
DESCRIPTOR = PLUGIN.descriptor()
AudioProtocolFactory = AudioProtocolPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
