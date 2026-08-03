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


def _register_builtin_protocols() -> None:
    entries = (
        ("openai-chat", OpenAIChatClient, OpenAIChatTarget, True, "chat", ()),
        ("kts", OpenAIChatClient, OpenAIChatTarget, True, "chat", ()),
        ("mistral-chat", OpenAIChatClient, OpenAIChatTarget, True, "chat", ()),
        ("openai-multimodal", OpenAIChatClient, OpenAIChatTarget, True, "chat", ()),
        ("mindie", OpenAIChatClient, OpenAIChatTarget, True, "chat", (("request_id_header", "x-request-id"),)),
        ("openai-completions", OpenAICompletionClient, OpenAICompletionTarget, True, "completion", ()),
        ("openai-embeddings", OpenAIEmbeddingClient, OpenAIEmbeddingTarget, False, "embedding", ()),
        ("openai-rerank", OpenAIRerankClient, OpenAIRerankTarget, False, "rerank", ()),
        ("openai-audio", OpenAIAudioClient, OpenAIAudioTarget, True, "audio", ()),
    )
    for name, client, target, streaming, input_kind, overrides in entries:
        PROTOCOLS.register(name, ProtocolDefinition(client, target, streaming, overrides), capabilities={
            "input_kinds": (input_kind,),
            "streaming": "optional" if streaming else "unsupported",
        })


def build_protocol_client(
    target, *, timeout_s: float, max_connections: int, protocol=None, middlewares=None
):
    definition = (
        protocol.factory
        if protocol is not None
        else PROTOCOLS.resolve(target.protocol.kind).factory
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
    spec = PROTOCOLS.resolve(target.protocol.kind)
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
