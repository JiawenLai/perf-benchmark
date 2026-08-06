from dataclasses import dataclass

from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.protocols import (
    openai_audio,
    openai_chat,
    openai_completions,
    openai_responses,
    openai_vectors,
)


@dataclass(frozen=True, slots=True)
class ProtocolDefinition:
    client_type: type
    target_type: type
    supports_stream: bool
    reserved_body_fields: frozenset[str]
    target_overrides: tuple[tuple[str, object], ...] = ()


PROTOCOLS = PluginRegistry[ProtocolDefinition]("protocol-client")


def _register_builtin_protocols() -> None:
    entries = (
        (
            "openai-chat", openai_chat.OpenAIChatClient, openai_chat.OpenAIChatTarget,
            True, "chat", openai_chat.OpenAIChatEncoder._RESERVED_BODY, (),
        ),
        (
            "openai-responses", openai_responses.OpenAIResponsesClient,
            openai_responses.OpenAIResponsesTarget, True, "chat",
            openai_responses.OpenAIResponsesEncoder._RESERVED, (),
        ),
        (
            "kts", openai_chat.OpenAIChatClient, openai_chat.OpenAIChatTarget, True, "chat",
            openai_chat.OpenAIChatEncoder._RESERVED_BODY, (),
        ),
        (
            "mistral-chat", openai_chat.OpenAIChatClient, openai_chat.OpenAIChatTarget,
            True, "chat", openai_chat.OpenAIChatEncoder._RESERVED_BODY, (),
        ),
        (
            "openai-multimodal", openai_chat.OpenAIChatClient, openai_chat.OpenAIChatTarget,
            True, "chat", openai_chat.OpenAIChatEncoder._RESERVED_BODY, (),
        ),
        (
            "mindie", openai_chat.OpenAIChatClient, openai_chat.OpenAIChatTarget, True, "chat",
            openai_chat.OpenAIChatEncoder._RESERVED_BODY,
            (("request_id_header", "x-request-id"),),
        ),
        (
            "openai-completions", openai_completions.OpenAICompletionClient,
            openai_completions.OpenAICompletionTarget, True, "completion",
            openai_completions.OpenAICompletionEncoder._RESERVED, (),
        ),
        (
            "openai-embeddings", openai_vectors.OpenAIEmbeddingClient,
            openai_vectors.OpenAIEmbeddingTarget, False, "embedding",
            ("model", "input", "truncate_prompt_tokens"), (),
        ),
        (
            "openai-rerank", openai_vectors.OpenAIRerankClient,
            openai_vectors.OpenAIRerankTarget, False, "rerank",
            ("model", "query", "documents", "truncate_prompt_tokens"), (),
        ),
        (
            "openai-audio", openai_audio.OpenAIAudioClient, openai_audio.OpenAIAudioTarget,
            True, "audio", openai_audio.OpenAIAudioEncoder._RESERVED, (),
        ),
    )
    for name, client, target, streaming, input_kind, reserved, overrides in entries:
        PROTOCOLS.register(name, ProtocolDefinition(client, target, streaming, frozenset(reserved), overrides), capabilities={
            "input_kinds": (input_kind,),
            "streaming": "optional" if streaming else "unsupported",
        })


def build_protocol_client(
    target,
    *,
    timeout_s: float,
    max_connections: int,
    protocol=None,
    middlewares=None,
    api_key: str = "",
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
        "api_key": api_key,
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
    if conflicting := spec.factory.reserved_body_fields.intersection(target.extra_body):
        raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
    return PluginBinding(
        category=spec.category,
        name=spec.name,
        version=spec.version,
        config={
            **target.protocol.model_dump(mode="json", exclude={"kind"}),
            "implementation": spec.factory.client_type.__name__,
        },
        capabilities=spec.capabilities,
        factory=spec.factory,
    )


_register_builtin_protocols()
