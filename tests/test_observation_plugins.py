from pathlib import Path

import asyncio

import pytest
from dataclasses import replace

from perf_benchmark.application.observability.observation_bindings import telemetry_sinks_from_bindings
from perf_benchmark.application.observability.telemetry import TelemetryCollector
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.host.contracts import (
    AnalyzerDefinition,
    DefinitionCompileContext,
    TelemetryDefinition,
)
from perf_benchmark.results.baseline import BaselineSet
from perf_benchmark.results.findings import BottleneckAnalysis
from perf_benchmark.results.schema import ResultDatabase
from test_baseline_analyzer import _add_trial


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


OBSERVATION_CASES = [
    ("prometheus-telemetry", "telemetry", {"max_series": 64}),
    ("bottleneck-analyzer", "analyzer", {"thresholds_pct": {"ttft_p50": 10.0}}),
]


@pytest.mark.parametrize(("plugin", "contract", "config"), OBSERVATION_CASES)
def test_observation_plugins_have_executable_factories(
    tmp_path: Path, plugin: str, contract: str, config: dict[str, object]
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {"name": plugin.rsplit("/", 1)[-1], "plugin": plugin, "config": config},
        expected_scope="execution",
    )
    provider = catalog.create_provider(
        activation, contract, DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    if contract == "telemetry":
        assert isinstance(provider, TelemetryDefinition)
        assert callable(provider.build_sink)
        assert provider.build_sink() is not None
    elif contract == "analyzer":
        assert isinstance(provider, AnalyzerDefinition)
        assert callable(provider.analyze)
    else:
        raise AssertionError(f"unexpected contract {contract!r}")
    source_module = (
        f"perf_benchmark.plugins.observation.{plugin.removeprefix('').replace('-', '_')}.plugin"
    )
    assert activation.manifest["source"] == source_module


def test_observation_conformance_cases_cover_every_installed_identity() -> None:
    installed = {
        item["plugin"]
        for item in _catalog().installed()
        if item["source"].startswith("perf_benchmark.plugins.observation.")
    }
    assert installed == {plugin for plugin, _contract, _config in OBSERVATION_CASES}


def test_observation_activation_is_strict() -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        catalog.activate(
            {
                "name": "telemetry",
                "plugin": "prometheus-telemetry",
                "config": {"unknown": True},
            },
            expected_scope="execution",
        )


@pytest.mark.asyncio
async def test_catalog_telemetry_sink_receives_collector_samples(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "prometheus-telemetry",
            "plugin": "prometheus-telemetry",
            "config": {"max_series": 32},
        },
        expected_scope="execution",
    )
    definition = catalog.create_provider(
        activation, "telemetry", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    binding = replace(activation, factory=definition)
    sink = telemetry_sinks_from_bindings((binding,))[0]

    class Sampler:
        def provenance(self):
            return {"tool_version": "test", "hardware_identity": "host"}

        def sample(self):
            return {"process_rss_bytes": 1.0}

    collector = TelemetryCollector(Sampler(), (sink,), queue_size=8, interval_s=0.01)
    await collector.start(run_id="run-1", trial_id="trial-1")
    await asyncio.sleep(0.05)
    await collector.stop()
    assert "perf_benchmark_telemetry_samples_total" in sink.render()


def test_catalog_analyzer_emits_bottleneck_analysis(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "facts.sqlite")
    _add_trial(database, "baseline", throughput=100, ttft=0.10)
    _add_trial(database, "candidate", throughput=50, ttft=0.20)
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "bottleneck-analyzer",
            "plugin": "bottleneck-analyzer",
            "config": {},
        },
        expected_scope="execution",
    )
    definition = catalog.create_provider(
        activation, "analyzer", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert isinstance(definition, AnalyzerDefinition)
    analysis = definition.analyze(
        database,
        BaselineSet(candidate_trial_id="candidate", baseline_trial_ids=("baseline",)),
    )
    assert isinstance(analysis, BottleneckAnalysis)
    assert analysis.findings
