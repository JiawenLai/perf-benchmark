from pathlib import Path

import asyncio

import pytest

from perf_benchmark.application.observability.observation_bindings import telemetry_sinks_from_bindings
from perf_benchmark.application.observability.telemetry import TelemetryCollector
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.registry import PluginRegistry
from perf_benchmark.plugins.host.contracts import (
    AnalyzerDefinition,
    DefinitionCompileContext,
    TelemetryDefinition,
)
from perf_benchmark.results.baseline import BaselineSet
from perf_benchmark.results.findings import BottleneckAnalysis
from perf_benchmark.results.schema import ResultDatabase
from test_baseline_analyzer import _add_trial


def _catalog() -> PluginRegistry:
    catalog = PluginRegistry()
    register(catalog)
    catalog.freeze()
    return catalog


def _observation(catalog, kind, plugin, config, tmp_path):
    return catalog.create(
        kind,
        plugin,
        config,
        context=DefinitionCompileContext(tmp_path / "facts.sqlite"),
        instance_name=plugin,
    )


OBSERVATION_CASES = [
    ("prometheus-telemetry", "telemetry", {"max_series": 64}),
    ("bottleneck-analyzer", "analyzer", {"thresholds_pct": {"ttft_p50": 10.0}}),
]


@pytest.mark.parametrize(("plugin", "contract", "config"), OBSERVATION_CASES)
def test_observation_plugins_have_executable_factories(
    tmp_path: Path, plugin: str, contract: str, config: dict[str, object]
) -> None:
    catalog = _catalog()
    instance = _observation(catalog, contract, plugin, config, tmp_path)
    provider = instance.provider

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
    assert catalog.resolve(contract, plugin).source == source_module


def test_observation_conformance_cases_cover_every_installed_identity() -> None:
    installed = {
        item.name
        for item in _catalog().all()
        if str(item.source).startswith("perf_benchmark.plugins.observation.")
    }
    assert installed == {plugin for plugin, _contract, _config in OBSERVATION_CASES}


def test_observation_activation_is_strict() -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        _observation(
            catalog,
            "telemetry",
            "prometheus-telemetry",
            {"unknown": True},
            Path("."),
        )


@pytest.mark.asyncio
async def test_catalog_telemetry_sink_receives_collector_samples(tmp_path: Path) -> None:
    catalog = _catalog()
    instance = _observation(
        catalog, "telemetry", "prometheus-telemetry", {"max_series": 32}, tmp_path
    )
    sink = telemetry_sinks_from_bindings((instance,))[0]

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
    definition = _observation(
        catalog, "analyzer", "bottleneck-analyzer", {}, tmp_path
    ).provider
    assert isinstance(definition, AnalyzerDefinition)
    analysis = definition.analyze(
        database,
        BaselineSet(candidate_trial_id="candidate", baseline_trial_ids=("baseline",)),
    )
    assert isinstance(analysis, BottleneckAnalysis)
    assert analysis.findings
