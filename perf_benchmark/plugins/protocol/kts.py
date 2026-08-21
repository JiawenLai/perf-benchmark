"""KTS Protocol Plugin."""

from perf_benchmark.config.models import KtsProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class KtsProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class KtsProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(KtsProtocolPluginConfig)


DESCRIPTOR = protocol_descriptor("builtin/kts", KtsProtocolConfig, KtsProtocolFactory(), __name__)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
