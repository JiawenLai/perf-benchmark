from dataclasses import dataclass
from types import MappingProxyType

from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.protocols import (
    openai_audio,
    openai_chat,
    openai_completions,
    openai_responses,
    openai_vectors,
)
from perf_benchmark.protocols.http import RequestHeaderMiddleware, build_request_middlewares
from perf_benchmark.protocols.api_keys import ApiKeySelector


@dataclass(frozen=True, slots=True)
class ProtocolDefinition:
    client_type: type
    target_type: type
    supports_stream: bool
    reserved_body_fields: frozenset[str]
    target_overrides: tuple[tuple[str, object], ...] = ()


PROTOCOLS = PluginRegistry[ProtocolDefinition]("protocol-client")

_NO_MEDIA = {
    "kinds": (),
    "placements": (),
    "max_item_bytes": 0,
    "max_aggregate_bytes": 0,
    "max_items": 0,
    "max_items_per_request": 0,
    "mixed_kinds": False,
}


def _media(*kinds: str, placement: str = "message-content", mixed: bool = True):
    return {
        "kinds": kinds,
        "placements": (placement,),
        "max_item_bytes": 20 * 1024 * 1024,
        "max_aggregate_bytes": 256 * 1024 * 1024,
        "max_items": 4096,
        "max_items_per_request": 16,
        "mixed_kinds": mixed,
    }


def _register_builtin_protocols() -> None:
    entries = (
        (
            "openai-chat",
            openai_chat.OpenAIChatClient,
            openai_chat.OpenAIChatTarget,
            True,
            "chat",
            openai_chat.OpenAIChatEncoder._RESERVED_BODY,
            (),
            _media("image"),
        ),
        (
            "openai-responses",
            openai_responses.OpenAIResponsesClient,
            openai_responses.OpenAIResponsesTarget,
            True,
            "chat",
            openai_responses.OpenAIResponsesEncoder._RESERVED,
            (),
            _media("image"),
        ),
        (
            "kts",
            openai_chat.OpenAIChatClient,
            openai_chat.OpenAIChatTarget,
            True,
            "chat",
            openai_chat.OpenAIChatEncoder._RESERVED_BODY,
            (),
            _NO_MEDIA,
        ),
        (
            "mistral-chat",
            openai_chat.OpenAIChatClient,
            openai_chat.OpenAIChatTarget,
            True,
            "chat",
            openai_chat.OpenAIChatEncoder._RESERVED_BODY,
            (),
            _NO_MEDIA,
        ),
        (
            "openai-multimodal",
            openai_chat.OpenAIChatClient,
            openai_chat.OpenAIChatTarget,
            True,
            "chat",
            openai_chat.OpenAIChatEncoder._RESERVED_BODY,
            (),
            _media("image", "audio", "video"),
        ),
        (
            "mindie",
            openai_chat.OpenAIChatClient,
            openai_chat.OpenAIChatTarget,
            True,
            "chat",
            openai_chat.OpenAIChatEncoder._RESERVED_BODY,
            (("request_id_header", "x-request-id"),),
            _NO_MEDIA,
        ),
        (
            "openai-completions",
            openai_completions.OpenAICompletionClient,
            openai_completions.OpenAICompletionTarget,
            True,
            "completion",
            openai_completions.OpenAICompletionEncoder._RESERVED,
            (),
            _NO_MEDIA,
        ),
        (
            "openai-embeddings",
            openai_vectors.OpenAIEmbeddingClient,
            openai_vectors.OpenAIEmbeddingTarget,
            False,
            "embedding",
            ("model", "input", "truncate_prompt_tokens"),
            (),
            _NO_MEDIA,
        ),
        (
            "openai-rerank",
            openai_vectors.OpenAIRerankClient,
            openai_vectors.OpenAIRerankTarget,
            False,
            "rerank",
            ("model", "query", "documents", "truncate_prompt_tokens"),
            (),
            _NO_MEDIA,
        ),
        (
            "openai-audio",
            openai_audio.OpenAIAudioClient,
            openai_audio.OpenAIAudioTarget,
            True,
            "audio",
            openai_audio.OpenAIAudioEncoder._RESERVED,
            (),
            _media("audio", placement="model-input", mixed=False),
        ),
    )
    for name, client, target, streaming, input_kind, reserved, overrides, media in entries:
        PROTOCOLS.register(
            name,
            ProtocolDefinition(client, target, streaming, frozenset(reserved), overrides),
            capabilities={
                "input_kinds": (input_kind,),
                "streaming": "optional" if streaming else "unsupported",
                "output_chunks": streaming,
                "media": media,
                "chat_features": (
                    ("tools",)
                    if name == "openai-responses"
                    else (
                        "tools",
                        "tool_choice",
                        "tool_calls",
                        "tool_results",
                    )
                    if input_kind == "chat"
                    else ()
                ),
                "record_controls": (),
            },
        )


def build_protocol_client(
    target,
    *,
    timeout_s: float,
    max_connections: int,
    protocol=None,
    middlewares=None,
    api_key: str = "",
    api_key_selector: ApiKeySelector | None = None,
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
    runtime_middlewares = (
        build_request_middlewares(
            target,
            timeout_s,
            api_key=api_key,
            api_key_selector=api_key_selector,
        )
        if middlewares is None
        else tuple(
            middleware.with_api_key_selector(api_key_selector)
            if isinstance(middleware, RequestHeaderMiddleware) and api_key_selector is not None
            else middleware.with_api_key(api_key)
            if isinstance(middleware, RequestHeaderMiddleware)
            else middleware
            for middleware in middlewares
        )
    )
    return definition.client_type(
        definition.target_type(**common),
        timeout_s=timeout_s,
        max_connections=max_connections,
        middlewares=runtime_middlewares,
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


def protocol_capabilities(name: str) -> MappingProxyType:
    """Return the frozen capability contract exposed to assembly and UI hosts."""
    spec = PROTOCOLS.resolve(name)
    capabilities = dict(spec.capabilities)
    capabilities.setdefault(
        "stream_events",
        ("started", "delta", "completed", "error")
        if spec.capabilities.get("streaming") != "unsupported"
        else (),
    )
    capabilities.setdefault("authentication", ("api-key",))
    capabilities.setdefault(
        "request_controls", ("model", "headers", "extra_body", "timeout", "stream")
    )
    return MappingProxyType(capabilities)


_register_builtin_protocols()
