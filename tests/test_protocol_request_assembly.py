from __future__ import annotations

from support import configured_effective_config

import pytest
from pydantic import ValidationError

from perf_benchmark.application.composition.assembly import build_plugin_graph
from perf_benchmark.config import (
    DatasetConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import (
    HttpRequest,
    apply_request_middlewares,
    configured_request_middleware_bindings,
)
from perf_benchmark.engine.support.observers import configured_response_observer_bindings
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding


def _config(tmp_path, target: TargetConfig, *, adapter: str = "openai-messages"):
    source = tmp_path / "requests.jsonl"
    source.touch()
    return configured_effective_config(
        target=target,
        dataset=DatasetConfig(
            path=source,
            profile=adapter,
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )


def _build_graph(config, **kwargs):
    binding = resolve_profile_binding(config.dataset.profile, config.dataset.profile_settings)
    return build_plugin_graph(
        config,
        profile_binding=binding,
        input_kind=binding.definition.capabilities.input_kinds[0],
        **kwargs,
    )


@pytest.mark.parametrize(
    ("kind", "endpoint", "stream"),
    (
        ("openai-chat", "/v1/chat/completions", True),
        ("kts", "/v1/chat/completions", True),
        ("mistral-chat", "/v1/chat/completions", True),
        ("openai-multimodal", "/v1/chat/completions", True),
        ("mindie", "/v1/chat/completions", True),
        ("openai-completions", "/v1/completions", True),
        ("openai-embeddings", "/v1/embeddings", False),
        ("openai-rerank", "/v1/rerank", False),
        ("openai-audio", "/v1/audio/transcriptions", True),
    ),
)
def test_protocol_plugin_configs_expand_strict_defaults(kind, endpoint, stream) -> None:
    target = TargetConfig(base_url="http://localhost", protocol={"kind": kind})

    assert target.protocol.kind == kind
    assert target.protocol.endpoint == endpoint
    assert target.protocol.stream is stream


def test_protocol_plugin_config_rejects_unknown_fields_with_exact_path() -> None:
    with pytest.raises(ValidationError) as captured:
        TargetConfig(
            base_url="http://localhost",
            protocol={"kind": "openai-chat", "unknown": True},
        )

    assert "protocol.openai-chat.unknown" in str(captured.value)


def test_target_rejects_flat_transport_fields() -> None:
    with pytest.raises(ValidationError, match="timeout_s"):
        TargetConfig(
            base_url="http://localhost",
            protocol={"kind": "openai-chat"},
            timeout_s=10,
        )


def test_configured_middleware_and_observer_order_is_frozen_and_redacted(tmp_path) -> None:
    target = TargetConfig(
        base_url="http://localhost",
        extra_headers={"X-Secret": "also-do-not-persist"},
        protocol={"kind": "mindie", "timeout_s": 12},
        middlewares=({"kind": "timeout"}, {"kind": "request-headers"}),
        observers=({"kind": "first-output"},),
    )

    graph = _build_graph(_config(tmp_path, target))
    middleware = configured_request_middleware_bindings(target, "x-request-id")
    observers = configured_response_observer_bindings(target)
    manifest = graph.manifest()

    assert [item.name for item in middleware] == ["timeout", "request-headers"]
    assert [item.name for item in observers] == ["first-output"]
    categories = [item.category for item in graph.bindings]
    assert "request-middleware" not in categories
    assert "response-observer" not in categories
    assert "protocol" in categories
    assert middleware[0].config == {"timeout_s": 12.0}
    assert middleware[1].config == {
        "header_names": ("X-Secret",),
        "request_id_header": "x-request-id",
    }
    assert "do-not-persist" not in str(manifest)
    assert "also-do-not-persist" not in str(manifest)


def test_explicit_empty_middleware_and_observer_configurations_produce_no_private_components(
    tmp_path,
) -> None:
    target = TargetConfig(
        base_url="http://localhost",
        middlewares=(),
        observers=(),
    )

    graph = _build_graph(_config(tmp_path, target))

    assert configured_request_middleware_bindings(target, None) == ()
    assert configured_response_observer_bindings(target) == ()
    categories = [item.category for item in graph.bindings]
    assert "request-middleware" not in categories
    assert "response-observer" not in categories


def test_profile_protocol_capability_mismatch_fails_during_assembly(tmp_path) -> None:
    config = _config(
        tmp_path,
        TargetConfig(
            base_url="http://localhost",
            protocol={"kind": "openai-embeddings"},
        ),
    )

    with pytest.raises(ValueError, match="canonical input kind 'chat'"):
        _build_graph(config)


def test_non_streaming_protocol_rejects_stream_during_config_parsing() -> None:
    with pytest.raises(ValidationError) as captured:
        TargetConfig(
            base_url="http://localhost",
            protocol={"kind": "openai-rerank", "stream": True},
        )

    assert "protocol.openai-rerank.stream" in str(captured.value)


def test_static_authorization_is_allowed_without_managed_key(tmp_path) -> None:
    target = TargetConfig(
        base_url="http://localhost",
        protocol={"kind": "openai-chat"},
        extra_headers={"authorization": "custom"},
    )

    _build_graph(_config(tmp_path, target))

    assert configured_request_middleware_bindings(target, None)[0].config["header_names"] == (
        "authorization",
    )


def test_request_id_header_conflict_fails_component_assembly(tmp_path) -> None:
    with pytest.raises((ValidationError, ValueError), match="request ID"):
        target = TargetConfig(
            base_url="http://localhost",
            protocol={"kind": "mindie"},
            extra_headers={"X-Request-ID": "spoofed"},
        )
        _build_graph(_config(tmp_path, target))


@pytest.mark.parametrize(
    ("kind", "reserved"),
    (
        ("openai-chat", "messages"),
        ("openai-chat", "max_tokens"),
        ("kts", "max_tokens"),
        ("mistral-chat", "max_tokens"),
        ("openai-multimodal", "max_tokens"),
        ("mindie", "max_tokens"),
        ("openai-completions", "prompt"),
        ("openai-embeddings", "input"),
        ("openai-rerank", "documents"),
        ("openai-audio", "file"),
        ("openai-responses", "input"),
    ),
)
def test_reserved_body_conflicts_fail_component_assembly(tmp_path, kind, reserved) -> None:
    adapter = {
        "openai-completions": "openai-completions",
        "openai-embeddings": "openai-embeddings",
        "openai-rerank": "openai-rerank",
        "openai-audio": "openai-audio",
    }.get(kind, "openai-messages")
    target = TargetConfig(
        base_url="http://localhost",
        protocol={"kind": kind},
        extra_body={reserved: "spoofed"},
    )

    with pytest.raises(ValueError, match="reserved fields"):
        _build_graph(_config(tmp_path, target, adapter=adapter))


def test_configured_middleware_instances_preserve_request_behavior() -> None:
    target = TargetConfig(
        base_url="http://localhost",
        model="m",
        extra_headers={"X-Trace": "trace"},
        protocol={"kind": "mindie", "timeout_s": 9},
    )
    spec = RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request-id",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=ChatInput((Message("user", "hello"),)),
        max_output_tokens=8,
    )

    request = apply_request_middlewares(
        HttpRequest("http://localhost", {}, json_body={}),
        spec,
        tuple(
            item.provider.with_api_key("secret")
            if item.name == "request-headers"
            else item.provider
            for item in configured_request_middleware_bindings(target, "x-request-id")
        ),
    )

    assert request.timeout_s == 9
    assert request.headers == {
        "Authorization": "Bearer secret",
        "Content-Type": "application/json",
        "X-Trace": "trace",
        "x-request-id": "request-id",
    }
