from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.dataset_preparation import (
    resolve_dataset_preparation_route,
)
from perf_benchmark.application.assembly import (
    PluginGraph,
    ResolvedSlot,
    RunSnapshot,
)
from perf_benchmark.application.components import build_plugin_graph
from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    THINK_TIME_POLICIES,
)
from perf_benchmark.application.scheduling import (
    resolve_scheduling_resolution,
    resolve_trial_input,
)
from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.application.trial_assembly import canonical_execution_workload
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.plugins import PluginBinding, PluginManifest, PluginRegistry
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.engine.observers import RESPONSE_OBSERVERS, build_response_observer
from perf_benchmark.protocols.http import REQUEST_MIDDLEWARES
from perf_benchmark.protocols.plugins import PROTOCOLS, build_protocol_client
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.datasets.preparation.media import MediaLimits


def _build_graph(config, **kwargs):
    binding = (
        None
        if config.dataset.profile is None
        else resolve_profile_binding(
            config.dataset.profile, config.dataset.profile_settings
        )
    )
    return build_plugin_graph(
        config,
        profile_binding=binding,
        input_kind=binding.definition.capabilities.input_kinds[0],
        **kwargs,
    )


class EmptyFeed:
    plan = FeedPlan()

    def fetch_units(self, _max_units: int, _max_bytes: int):
        return ()

    def exhausted(self) -> bool:
        return True


def _scheduling_graph(workload):
    return PluginGraph((PluginBinding(
        "workload", f"test/{workload.kind}", "1",
        config=workload.model_dump(mode="json"),
        factory=CONTROLLERS.resolve(workload.kind).factory,
    ),))


def test_plugin_registry_supports_decorator_binding_and_freeze() -> None:
    registry = PluginRegistry("example")

    @registry.register("one", version="2", capabilities={"kind": "chat"})
    def factory(value):
        return value

    assert registry.resolve("one").factory is factory
    assert registry.binding("one", config={"enabled": True}).as_dict() == {
        "category": "example",
        "name": "one",
        "version": "2",
        "config": {"enabled": True},
        "capabilities": {"kind": "chat"},
        "order": 0,
        "criticality": "required",
    }

    with pytest.raises(ValueError, match="duplicate"):
        registry.register("one", factory)
    with pytest.raises(ValueError, match="unknown"):
        registry.resolve("missing")

    registry.freeze()
    with pytest.raises(RuntimeError, match="frozen"):
        registry.register("two", factory)


def test_plugin_manifest_is_validated_and_kept_separate_from_activation() -> None:
    manifest = PluginManifest(
        plugin_id="reference",
        version="2",
        runtime="go-process",
        provides=("runtime-adapter/v1",),
        requires=("fact-events/v1",),
        permissions=("network",),
    )
    registry = PluginRegistry("runtime-adapter")

    @registry.register("reference", version="2", manifest=manifest)
    def factory():
        return None

    assert registry.resolve("reference").manifest == manifest
    assert manifest.as_dict()["runtime"] == "go-process"
    assert registry.resolve("reference").factory is factory

    with pytest.raises(ValueError, match="identity"):
        PluginRegistry("runtime-adapter").register(
            "reference",
            version="2",
            manifest=PluginManifest(plugin_id="other", version="2"),
        )(factory)


def test_component_graph_enforces_single_and_multi_binding_slots() -> None:
    graph = PluginGraph(
        (
            PluginBinding("single", "one", "1"),
            PluginBinding("multi", "first", "1", order=1),
            PluginBinding("multi", "second", "1", order=2),
        )
    )

    assert graph.plugin("single").name == "one"
    assert [item.name for item in graph.plugins("multi")] == ["first", "second"]
    with pytest.raises(ValueError):
        graph.plugin("missing")
    with pytest.raises(ValueError):
        graph.plugin("multi")


def test_component_graph_deeply_freezes_binding_manifest_values() -> None:
    source_config = {"options": {"headers": ["one", "two"]}}
    source_capabilities = {"input_kinds": ["chat"], "limits": {"tokens": [1, 2]}}
    graph = PluginGraph(
        (
            PluginBinding(
                "protocol-client",
                "custom",
                "1",
                config=source_config,
                capabilities=source_capabilities,
            ),
        )
    )
    original_manifest = graph.manifest()
    original_hash = graph.manifest_hash()

    source_config["options"]["headers"].append("three")
    source_capabilities["limits"]["tokens"][0] = 99
    serialized = graph.manifest()
    serialized[0]["config"]["options"]["headers"].append("four")
    serialized[0]["capabilities"]["limits"]["tokens"][1] = 88

    assert graph.manifest() == original_manifest
    assert graph.manifest_hash() == original_hash
    with pytest.raises(TypeError):
        graph.bindings[0].config["options"]["headers"][0] = "changed"
    with pytest.raises(TypeError):
        graph.bindings[0].capabilities["limits"]["tokens"] += (3,)


def test_run_snapshot_isolated_from_later_control_plane_changes() -> None:
    registry = PluginRegistry("runtime-adapter")
    registry.register("reference", lambda: None, version="1")
    registry.freeze()
    graph = PluginGraph(
        (PluginBinding("runtime-adapter", "reference", "1"),),
        (ResolvedSlot("runtime-adapter", ("runtime",), 1, 1),),
    )
    configuration = {"runtime": {"kind": "reference", "options": {"limit": 1}}}
    snapshot = RunSnapshot(
        profile={"name": "reference", "version": "1"},
        configuration=configuration,
        plugin_graph=graph,
        graph_hash=graph.manifest_hash(),
        snapshot_hash=graph.manifest_hash(),
    )
    original_hash = snapshot.snapshot_hash
    configuration["runtime"]["options"]["limit"] = 99

    with pytest.raises(TypeError):
        snapshot.configuration["runtime"]["options"]["limit"] = 2
    with pytest.raises(RuntimeError, match="frozen"):
        registry.register("replacement", lambda: None, version="2")

    replacement = graph.with_slot_bindings(
        {"runtime-adapter": (PluginBinding("runtime-adapter", "replacement", "2"),)}
    )
    assert snapshot.plugin_graph is graph
    assert snapshot.snapshot_hash == original_hash
    assert snapshot.plugin_graph.plugin("runtime-adapter").name == "reference"
    assert replacement.plugin("runtime-adapter").name == "replacement"


def test_builtin_component_categories_are_frozen_by_component_composition(
    tmp_path: Path,
) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        '{"id":"request-1","messages":[{"role":"user","content":"hi"}],'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},'
        '"token_name":"user-1","created":"2026-01-01T00:00:00Z"}\n'
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )

    graph = _build_graph(config)

    assert graph.bindings
    assert graph.plugin("workload").name == "builtin/fixed-concurrency"
    assert not {
        "workload-controller",
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
        "trial-planner",
        "warmup-planner",
    }.intersection(item["slot"] for item in graph.manifest())
    assert not {
        "dataset-reader", "record-normalizer", "workload-builder"
    }.intersection(item.category for item in graph.bindings)
    assert graph.manifest_hash() == _build_graph(config).manifest_hash()
    assert all(
        registry.frozen
        for registry in (
            THINK_TIME_POLICIES,
            CONTEXT_POLICIES,
            ADMISSION_POLICIES,
            CONTROLLERS,
            PROTOCOLS,
            REQUEST_MIDDLEWARES,
            RESPONSE_OBSERVERS,
        )
    )
    workload = canonical_execution_workload(config)
    trial = resolve_trial_input(
        "run", "trial", EmptyFeed(), resolve_scheduling_resolution(
            workload, plugin_graph=graph
        ),
        global_seed=config.seed,
        trial_identity="trial",
    )
    assert [item["name"] for item in trial.policy.manifest()["bindings"]] == [
        "builtin/fixed-concurrency",
        "fixed-concurrency",
        "capacity",
        "always-admit",
        "not-applicable",
        "not-applicable",
        "not-applicable",
        "not-applicable",
    ]


@pytest.mark.asyncio
async def test_component_graph_factories_execute_without_registry_resolution(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        '{"id":"request-1","messages":[{"role":"user","content":"hi"}],'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},'
        '"token_name":"user-1","created":"2026-01-01T00:00:00Z"}\n'
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    graph = _build_graph(config)
    workload = canonical_execution_workload(config)
    resolution = resolve_scheduling_resolution(workload, plugin_graph=_scheduling_graph(workload))

    def fail_resolve(_name):
        raise AssertionError("frozen Run components must not resolve their Registry again")

    for registry in (
        ADMISSION_POLICIES,
        CONTROLLERS,
        PROTOCOLS,
        REQUEST_MIDDLEWARES,
        RESPONSE_OBSERVERS,
    ):
        monkeypatch.setattr(registry, "resolve", fail_resolve)

    profile_binding = resolve_profile_binding(
        config.dataset.profile, config.dataset.profile_settings
    )
    scope = PreparedDatasetScope.acquire(
        config.dataset,
        workload,
        global_seed=config.seed,
        route=resolve_dataset_preparation_route(
            config.dataset, workload, profile_binding=profile_binding
        ),
    )
    prepared = scope.prepared
    selection_service = configured_selection_assembly(
        tmp_path / "selections", config.selection, media_limits=MediaLimits()
    )
    selection = selection_service.materialize(
        prepared, selection_service.select(prepared, "run")
    )
    assert selection.manifest.selected_count == 1
    assert resolve_trial_input(
        "run", "trial", EmptyFeed(), resolution, global_seed=config.seed,
        trial_identity="trial",
    )
    client = build_protocol_client(
        config.target,
        timeout_s=1,
        max_connections=1,
        protocol=graph.plugin("protocol-client"),
        middlewares=tuple(item.factory for item in graph.plugins("request-middleware")),
    )
    observer = build_response_observer(
        object(),
        "run",
        "trial",
        "request",
        plugins=graph.plugins("response-observer"),
    )

    assert observer
    await client.close()
    scope.release()
