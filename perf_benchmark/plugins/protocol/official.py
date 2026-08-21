"""Official Protocol Plugin roster backed by the Chassis protocol clients."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.config.models import (
    KtsProtocolPluginConfig,
    MindIEProtocolPluginConfig,
    MistralChatProtocolPluginConfig,
    OpenAIAudioProtocolPluginConfig,
    OpenAICompletionsProtocolPluginConfig,
    OpenAIEmbeddingsProtocolPluginConfig,
    OpenAIMultimodalProtocolPluginConfig,
    OpenAIRerankProtocolPluginConfig,
    OpenAIResponsesProtocolPluginConfig,
    ApiKeyWeight,
    TargetConfig,
)
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class OfficialProtocolConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str
    model: str = ""
    endpoint: str
    stream: bool = True
    timeout_s: float = Field(default=21600, gt=0)
    api_key_strategy: Literal["round-robin", "random"] = "round-robin"
    api_key_weights: tuple[ApiKeyWeight, ...] | None = None
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)


class ResponsesProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/responses"


class KtsProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MistralChatProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MultimodalProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class MindIEProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/chat/completions"


class CompletionsProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/completions"


class EmbeddingsProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/embeddings"
    stream: Literal[False] = False


class RerankProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/rerank"
    stream: Literal[False] = False


class AudioProtocolConfig(OfficialProtocolConfig):
    endpoint: str = "/v1/audio/transcriptions"


def _target(config: OfficialProtocolConfig, protocol: object) -> TargetConfig:
    return TargetConfig(
        base_url=config.base_url,
        model=config.model,
        protocol=protocol,
        extra_headers=config.extra_headers,
        extra_body=config.extra_body,
    )


class _Factory:
    def __init__(self, protocol_type: type, *, fixed_stream: bool | None = None) -> None:
        self._protocol_type = protocol_type
        self._fixed_stream = fixed_stream

    def __call__(self, config: OfficialProtocolConfig, _context: DefinitionCompileContext) -> TargetConfig:
        values = {
            "endpoint": config.endpoint,
            "stream": config.stream if self._fixed_stream is None else self._fixed_stream,
            "timeout_s": config.timeout_s,
        }
        if "api_key_strategy" in config.model_fields_set:
            values["api_key_strategy"] = config.api_key_strategy
        if "api_key_weights" in config.model_fields_set:
            values["api_key_weights"] = config.api_key_weights
        return _target(config, self._protocol_type(**values))


def _descriptor(
    plugin: str,
    config_schema: type[OfficialProtocolConfig],
    protocol_type: type,
    *,
    fixed_stream: bool | None = None,
) -> PluginDescriptor:
    factory = _Factory(protocol_type, fixed_stream=fixed_stream)
    return PluginDescriptor(
        plugin=plugin,
        version="1",
        scope="run",
        config_schema=config_schema,
        provides=("protocol",),
        factory=factory,
        source=__name__,
    )


DESCRIPTORS = (
    _descriptor("builtin/openai-responses", ResponsesProtocolConfig, OpenAIResponsesProtocolPluginConfig),
    _descriptor("builtin/kts", KtsProtocolConfig, KtsProtocolPluginConfig),
    _descriptor("builtin/mistral-chat", MistralChatProtocolConfig, MistralChatProtocolPluginConfig),
    _descriptor("builtin/openai-multimodal", MultimodalProtocolConfig, OpenAIMultimodalProtocolPluginConfig),
    _descriptor("builtin/mindie", MindIEProtocolConfig, MindIEProtocolPluginConfig),
    _descriptor("builtin/openai-completions", CompletionsProtocolConfig, OpenAICompletionsProtocolPluginConfig),
    _descriptor(
        "builtin/openai-embeddings",
        EmbeddingsProtocolConfig,
        OpenAIEmbeddingsProtocolPluginConfig,
        fixed_stream=False,
    ),
    _descriptor(
        "builtin/openai-rerank",
        RerankProtocolConfig,
        OpenAIRerankProtocolPluginConfig,
        fixed_stream=False,
    ),
    _descriptor("builtin/openai-audio", AudioProtocolConfig, OpenAIAudioProtocolPluginConfig),
)


def register(catalog: IndependentPluginCatalog) -> None:
    for descriptor in DESCRIPTORS:
        catalog.register(descriptor)


__all__ = [
    "AudioProtocolConfig",
    "CompletionsProtocolConfig",
    "DESCRIPTORS",
    "EmbeddingsProtocolConfig",
    "KtsProtocolConfig",
    "MindIEProtocolConfig",
    "MistralChatProtocolConfig",
    "MultimodalProtocolConfig",
    "RerankProtocolConfig",
    "ResponsesProtocolConfig",
    "register",
]
