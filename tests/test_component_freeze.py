from __future__ import annotations

from support import configured_effective_config, workload_compilation_for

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
from perf_benchmark.engine.workload_resolution import CONTROLLERS
from perf_benchmark.application.scheduling import (
    resolve_scheduling_resolution,
    resolve_trial_input,
)
from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.application.trial_assembly import canonical_execution_workload
from perf_benchmark.config import (
    DatasetConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.plugin_catalog import PluginActivation
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.engine.observers import (
    build_response_observer,
    configured_response_observer_bindings,
)
from perf_benchmark.protocols.plugins import build_protocol_client
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.datasets.preparation.media import MediaLimits


def _build_graph(config, **kwargs):
    binding = (
        None
        if config.dataset.profile is None
        else resolve_profile_binding(config.dataset.profile, config.dataset.profile_settings)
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
    return PluginGraph(
        (
            PluginActivation(
                name=f"test/{workload.kind}",
                plugin=f"test/{workload.kind}",
                version="1",
                scope="execution",
                config=workload.model_dump(mode="json"),
                criticality="required",
                provides=("workload",),
                factory=CONTROLLERS[workload.kind],
            ),
        )
    )


def test_component_graph_enforces_single_and_multi_binding_slots() -> None:
    graph = PluginGraph(
        (
            PluginActivation(
                name="one",
                plugin="one",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("single",),
            ),
            PluginActivation(
                name="first",
                plugin="first",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("multi",),
                order=1,
            ),
            PluginActivation(
                name="second",
                plugin="second",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("multi",),
                order=2,
            ),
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
            PluginActivation(
                name="custom",
                plugin="custom",
                version="1",
                scope="execution",
                config=source_config,
                criticality="required",
                provides=("protocol",),
                manifest={"capabilities": source_capabilities},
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
    graph = PluginGraph(
        (
            PluginActivation(
                name="reference",
                plugin="reference",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("runtime-adapter",),
            ),
        ),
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

    replacement = graph.with_slot_bindings(
        {
            "runtime-adapter": (
                PluginActivation(
                    name="replacement",
                    plugin="replacement",
                    version="2",
                    scope="execution",
                    config={},
                    criticality="required",
                    provides=("runtime-adapter",),
                ),
            )
        }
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
    config = configured_effective_config(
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
    assert not {"dataset-reader", "record-normalizer", "workload-builder"}.intersection(
        item.category for item in graph.bindings
    )
    assert graph.manifest_hash() == _build_graph(config).manifest_hash()
    workload = canonical_execution_workload(config)
    trial = resolve_trial_input(
        "run",
        "trial",
        EmptyFeed(),
        resolve_scheduling_resolution(workload_compilation_for(workload), plugin_graph=graph),
        global_seed=config.seed,
        trial_identity="trial",
    )
    assert trial.policy.manifest()["bindings"][0]["name"] == "builtin/fixed-concurrency"
    assert trial.policy.policy_hash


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
    config = configured_effective_config(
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
    resolution = resolve_scheduling_resolution(
        workload_compilation_for(workload), plugin_graph=_scheduling_graph(workload)
    )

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
    selection = selection_service.materialize(prepared, selection_service.select(prepared, "run"))
    assert selection.manifest.selected_count == 1
    assert resolve_trial_input(
        "run",
        "trial",
        EmptyFeed(),
        resolution,
        global_seed=config.seed,
        trial_identity="trial",
    )
    client = build_protocol_client(
        config.target,
        timeout_s=1,
        max_connections=1,
        protocol=graph.plugin("protocol"),
    )
    observer = build_response_observer(
        object(),
        "run",
        "trial",
        "request",
        plugins=configured_response_observer_bindings(config.target),
    )

    assert observer
    await client.close()
    scope.release()
