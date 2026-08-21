"""MindIE Protocol Plugin."""

from perf_benchmark.config.models import MindIEProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    ProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class MindIEProtocolConfig(ProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MindIEProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(MindIEProtocolPluginConfig)


DESCRIPTOR = protocol_descriptor(
    "builtin/mindie", MindIEProtocolConfig, MindIEProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
