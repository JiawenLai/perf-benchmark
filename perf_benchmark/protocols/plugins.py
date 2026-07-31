from __future__ import annotations

from dataclasses import dataclass

from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.protocols.openai_audio import OpenAIAudioClient, OpenAIAudioTarget
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatTarget
from perf_benchmark.protocols.openai_completions import (
    OpenAICompletionClient,
    OpenAICompletionTarget,
)
from perf_benchmark.protocols.openai_vectors import (
    OpenAIEmbeddingClient,
    OpenAIEmbeddingTarget,
    OpenAIRerankClient,
    OpenAIRerankTarget,
)


@dataclass(frozen=True, slots=True)
class ProtocolDefinition:
    client_type: type
    target_type: type
    supports_stream: bool
    target_overrides: tuple[tuple[str, object], ...] = ()


PROTOCOLS = PluginRegistry[ProtocolDefinition]("protocol-client")


def protocol_plugin(
    name: str,
    *,
    version: str = "1",
    input_kinds: tuple[str, ...],
    streaming: str,
):
    return PROTOCOLS.register(
        name,
        version=version,
        capabilities={"input_kinds": input_kinds, "streaming": streaming},
    )


def _register_builtin_protocols() -> None:
    chat = ProtocolDefinition(OpenAIChatClient, OpenAIChatTarget, True)
    for name in ("openai-chat", "kts", "mistral-chat", "openai-multimodal"):
        PROTOCOLS.register(
            name,
            chat,
            capabilities={"input_kinds": ("chat",), "streaming": "optional"},
        )
    PROTOCOLS.register(
        "mindie",
        ProtocolDefinition(
            OpenAIChatClient,
            OpenAIChatTarget,
            True,
            (("request_id_header", "x-request-id"),),
        ),
        capabilities={"input_kinds": ("chat",), "streaming": "optional"},
    )
    PROTOCOLS.register(
        "openai-completions",
        ProtocolDefinition(OpenAICompletionClient, OpenAICompletionTarget, True),
        capabilities={"input_kinds": ("completion",), "streaming": "optional"},
    )
    PROTOCOLS.register(
        "openai-embeddings",
        ProtocolDefinition(OpenAIEmbeddingClient, OpenAIEmbeddingTarget, False),
        capabilities={"input_kinds": ("embedding",), "streaming": "unsupported"},
    )
    PROTOCOLS.register(
        "openai-rerank",
        ProtocolDefinition(OpenAIRerankClient, OpenAIRerankTarget, False),
        capabilities={"input_kinds": ("rerank",), "streaming": "unsupported"},
    )
    PROTOCOLS.register(
        "openai-audio",
        ProtocolDefinition(OpenAIAudioClient, OpenAIAudioTarget, True),
        capabilities={"input_kinds": ("audio",), "streaming": "optional"},
    )


def resolve_protocol(name: str):
    return PROTOCOLS.resolve(name)


def build_protocol_client(
    target, *, timeout_s: float, max_connections: int, protocol=None, middlewares=None
):
    definition = (
        protocol.factory
        if protocol is not None
        else resolve_protocol(target.protocol.kind).factory
    )
    common = {
        "base_url": target.base_url,
        "endpoint": target.protocol.endpoint,
        "model": target.model,
        "api_key": target.api_key.get_secret_value(),
        "extra_headers": target.extra_headers,
        "extra_body": target.extra_body,
    }
    if definition.supports_stream:
        common["stream"] = target.protocol.stream
    common.update(definition.target_overrides)
    return definition.client_type(
        definition.target_type(**common),
        timeout_s=timeout_s,
        max_connections=max_connections,
        middlewares=middlewares,
    )


def protocol_binding(target) -> PluginBinding:
    spec = resolve_protocol(target.protocol.kind)
    definition = spec.factory
    return PluginBinding(
        category=spec.category,
        name=spec.name,
        version=spec.version,
        config={
            **target.protocol.model_dump(mode="json", exclude={"kind"}),
            "implementation": definition.client_type.__name__,
        },
        capabilities=spec.capabilities,
        factory=definition,
    )


_register_builtin_protocols()
