from __future__ import annotations

import subprocess
import sys
import textwrap
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.application import prepare_dataset
from perf_benchmark.application.components import ComponentGraph, build_component_graph
from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    THINK_TIME_POLICIES,
)
from perf_benchmark.application.scheduling import resolve_trial_input
from perf_benchmark.application.selection_assembly import SelectionAssemblyService
from perf_benchmark.application.subscribers import build_event_publisher
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    SelectionConfigModel,
    TargetConfig,
)
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.core.events import RunPhase
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.selection_plugins import ORDERERS, SELECTORS
from perf_benchmark.datasets.plugins import ADAPTERS, BUILDERS, READERS, TRANSFORMS
from perf_benchmark.engine.observers import RESPONSE_OBSERVERS, build_response_observer
from perf_benchmark.protocols.http import REQUEST_MIDDLEWARES
from perf_benchmark.protocols.plugins import PROTOCOLS, build_protocol_client
from perf_benchmark.results.reducer import OnlineMetricsReducer


class EmptyFeed:
    plan = FeedPlan()

    def fetch_units(self, _max_units: int, _max_bytes: int):
        return ()

    def exhausted(self) -> bool:
        return True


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


def test_component_graph_enforces_single_and_multi_binding_slots() -> None:
    graph = ComponentGraph(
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
    graph = ComponentGraph(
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


def test_component_graph_slot_replacement_preserves_original_slot_position() -> None:
    graph = ComponentGraph(
        (
            PluginBinding("reader", "reader", "1", order=0),
            PluginBinding("selector", "all", "1", order=1),
            PluginBinding("orderer", "preserved", "1", order=2),
            PluginBinding("protocol", "openai", "1", order=3),
        )
    )

    replaced = graph.with_slot_bindings(
        {
            "selector": (PluginBinding("selector", "input-token-range", "1"),),
            "orderer": (PluginBinding("orderer", "random", "1"),),
        }
    )

    assert [(binding.category, binding.name) for binding in replaced.bindings] == [
        ("reader", "reader"),
        ("selector", "input-token-range"),
        ("orderer", "random"),
        ("protocol", "openai"),
    ]
    assert [binding.order for binding in replaced.bindings] == list(range(4))


def test_run_assembly_freezes_dataset_registries() -> None:
    script = textwrap.dedent(
        """
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from perf_benchmark.application.components import build_component_graph
        from perf_benchmark.config import (
            DatasetConfig,
            EffectiveConfig,
            FixedConcurrencyConfig,
            ResultsConfig,
            TargetConfig,
        )
        from perf_benchmark.datasets.plugins import (
            ADAPTERS, READERS,
        )

        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "rows.jsonl"
            source.touch()
            dataset = DatasetConfig(
                path=source,
                adapter={"kind": "openai-messages"},
                work_dir=root / "work",
            )
            graph = build_component_graph(
                EffectiveConfig(
                    target=TargetConfig(base_url="http://localhost", model="m"),
                    dataset=dataset,
                    workload=FixedConcurrencyConfig(concurrency=1),
                    results=ResultsConfig(database=root / "results.db"),
                )
            )
            assert graph.plugin("dataset-reader").name == "jsonl"
            adapter = graph.dataset_plan().adapter.factory()
            assert adapter.normalizer is not None
            assert ADAPTERS.frozen and READERS.frozen
        """
    )

    subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).parents[1],
        check=True,
    )


def test_builtin_component_categories_are_frozen_by_component_composition(
    tmp_path: Path,
) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text('{"messages":[{"role":"user","content":"hi"}]}\n')
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            transforms=({"kind": "fixed-output-tokens", "output_tokens": 96},),
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )

    graph = build_component_graph(config)

    assert graph.bindings
    assert graph.plugin("admission-policy").name == "always-admit"
    assert graph.plugin("dataset-transform").config == {"output_tokens": 96}
    assert [
        item.category
        for item in graph.bindings
        if item.category in {
            "dataset-reader",
            "record-adapter",
            "dataset-transform",
            "workload-builder",
        }
    ] == [
        "dataset-reader",
        "record-adapter",
        "dataset-transform",
        "workload-builder",
    ]
    assert graph.manifest_hash() == build_component_graph(config).manifest_hash()
    assert all(
        registry.frozen
        for registry in (
            READERS,
            ADAPTERS,
            BUILDERS,
            TRANSFORMS,
            SELECTORS,
            ORDERERS,
            THINK_TIME_POLICIES,
            CONTEXT_POLICIES,
            ADMISSION_POLICIES,
            CONTROLLERS,
            PROTOCOLS,
            REQUEST_MIDDLEWARES,
            RESPONSE_OBSERVERS,
        )
    )
    trial = resolve_trial_input(
        "run", "trial", EmptyFeed(), config.workload, graph
    )
    assert [item["name"] for item in trial.policy.manifest()["bindings"]] == [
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
    source.write_text('{"messages":[{"role":"user","content":"hi"}]}\n')
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            transforms=({"kind": "fixed-output-tokens", "output_tokens": 96},),
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    graph = build_component_graph(config)

    def fail_resolve(_name):
        raise AssertionError("frozen Run components must not resolve their Registry again")

    for registry in (
        READERS,
        ADAPTERS,
        BUILDERS,
        TRANSFORMS,
        SELECTORS,
        ORDERERS,
        ADMISSION_POLICIES,
        CONTROLLERS,
        PROTOCOLS,
        REQUEST_MIDDLEWARES,
        RESPONSE_OBSERVERS,
    ):
        monkeypatch.setattr(registry, "resolve", fail_resolve)

    pipeline, prepare_config, prepared = prepare_dataset(
        config.dataset, config.workload, component_graph=graph
    )
    selection = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(),
        bindings=(*graph.plugins("selector"), graph.plugin("orderer")),
    ).apply(prepared, "run")
    assert selection.manifest.selected_count == 1
    assert any(item["category"] == "dataset-transform" for item in prepared.manifest.plugin_bindings)
    assert resolve_trial_input(
        "run", "trial", EmptyFeed(), config.workload, graph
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

    class Store:
        def ingest(self, _event) -> None:
            pass

    publisher = build_event_publisher(
        OnlineMetricsReducer(),
        Store(),
        default_phase=RunPhase.STEADY,
    )
    assert observer and publisher
    await client.close()
    pipeline.release(prepared, prepare_config)


def test_dataset_composition_preserves_all_frozen_transform_bindings(tmp_path: Path) -> None:
    class PassthroughTransform:
        name, version = "passthrough", "1"

        def apply(self, normalized):
            return normalized

        def fingerprint(self):
            return {}

    source = tmp_path / "requests.jsonl"
    source.write_text('{"messages":[{"role":"user","content":"hi"}]}\n')
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            transforms=({"kind": "fixed-output-tokens", "output_tokens": 96},),
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    graph = build_component_graph(config)
    bindings = list(graph.bindings)
    builder_index = next(
        index for index, item in enumerate(bindings) if item.category == "workload-builder"
    )
    bindings.insert(
        builder_index,
        PluginBinding(
            "dataset-transform",
            "passthrough",
            "1",
            factory=lambda: PassthroughTransform(),
        ),
    )
    graph = ComponentGraph(
        tuple(replace(binding, order=order) for order, binding in enumerate(bindings))
    )

    pipeline, prepare_config, prepared = prepare_dataset(
        config.dataset, config.workload, component_graph=graph
    )

    assert [transform.name for transform in pipeline.transforms] == [
        "fixed-output-tokens",
        "passthrough",
    ]
    assert [
        item["name"]
        for item in prepared.manifest.plugin_bindings
        if item["category"] == "dataset-transform"
    ] == ["fixed-output-tokens", "passthrough"]
    pipeline.release(prepared, prepare_config)


def test_dataset_plan_freezes_complete_conversation_construction_inputs(
    tmp_path: Path,
) -> None:
    source = tmp_path / "conversations.jsonl"
    source.write_text("")
    dataset = DatasetConfig(
        path=source,
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
        allow_user_key_fallback=True,
        idle_gap_seconds=12.5,
        ingest_batch_rows=37,
        ingest_batch_bytes=2 * 1024 * 1024,
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
    )
    graph = build_component_graph(
        EffectiveConfig(
            target=TargetConfig(base_url="http://localhost", model="m"),
            dataset=dataset,
            workload=workload,
            results=ResultsConfig(database=tmp_path / "results.db"),
        )
    )
    builder_manifest = graph.plugin("workload-builder").as_dict()

    dataset.idle_gap_seconds = 99
    dataset.allow_user_key_fallback = False
    pipeline, prepare_config, prepared = prepare_dataset(
        dataset, workload, component_graph=graph
    )

    assert builder_manifest["config"] == {
        "allow_user_key_fallback": True,
        "idle_gap_seconds": 12.5,
        "unit_kind": "conversation",
    }
    assert pipeline.builder.fingerprint() == {
        "allow_user_key_fallback": True,
        "idle_gap_seconds": 12.5,
    }
    pipeline.release(prepared, prepare_config)


def test_dataset_plan_factory_does_not_expose_mutable_construction_models(
    tmp_path: Path,
) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    dataset = DatasetConfig(
        path=source,
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
        ingest_batch_rows=37,
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=dataset,
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    binding = build_component_graph(config).plugin("workload-builder")

    captured = getattr(binding.factory, "args", getattr(binding.factory, "arguments", ()))
    assert all(not hasattr(argument, "model_fields") for argument in captured)
    dataset.ingest_batch_rows = 99

    assert binding.factory().fingerprint()["batch_rows"] == 37


def test_session_controller_uses_frozen_policy_factories(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "conversations.jsonl"
    source.touch()
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
    )
    graph = build_component_graph(
        EffectiveConfig(
            target=TargetConfig(base_url="http://localhost", model="m"),
            dataset=DatasetConfig(
                path=source,
                adapter={"kind": "openai-messages"},
                work_dir=tmp_path / "work",
            ),
            workload=workload,
            results=ResultsConfig(database=tmp_path / "results.db"),
        )
    )

    def fail_resolve(_name):
        raise AssertionError("frozen controller policies must not resolve again")

    for registry in (CONTROLLERS, THINK_TIME_POLICIES, CONTEXT_POLICIES):
        monkeypatch.setattr(registry, "resolve", fail_resolve)

    trial = resolve_trial_input(
        "run",
        "trial",
        EmptyFeed(),
        workload,
        graph,
    )
    assert [item["category"] for item in trial.policy.manifest()["bindings"]] == [
        "workload-controller",
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
    ]
