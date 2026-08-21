"""OpenAI Rerank Protocol Plugin."""

from typing import Literal

from perf_benchmark.config.models import OpenAIRerankProtocolPluginConfig
from perf_benchmark.plugins.protocol.common import (
    OfficialProtocolConfig,
    ProtocolPluginFactory,
    protocol_descriptor,
)


class RerankProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/rerank"
    stream: Literal[False] = False


class RerankProtocolFactory(ProtocolPluginFactory):
    def __init__(self) -> None:
        super().__init__(OpenAIRerankProtocolPluginConfig, fixed_stream=False)


DESCRIPTOR = protocol_descriptor(
    "builtin/openai-rerank", RerankProtocolConfig, RerankProtocolFactory(), __name__
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
