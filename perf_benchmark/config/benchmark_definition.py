"""Public Benchmark Definition and its Chassis compiler."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from perf_benchmark.config.models import (
    EffectiveConfig,
    ExporterPluginConfig,
    ReporterPluginConfig,
    ResultSinkPluginConfig,
    ResultsConfig,
)
from perf_benchmark.plugins.host.registry import PluginInstance, plugin_registry
from perf_benchmark.plugins.host.contracts import (
    DefinitionCompileContext,
    SelectionCompilation,
    ProtocolProvider,
    WorkloadCompilation,
)
from perf_benchmark.results.quality_config import QualityConfig


# Explicit Delivery Plugin id → ResultsConfig kind. No suffix stripping.
_DELIVERY_KIND_BY_PLUGIN: dict[str, str] = {
    "console-reporter": "console",
    "html-exporter": "html",
    "csv-exporter": "csv",
    "requests-csv-exporter": "requests-csv",
    "xlsx-exporter": "xlsx",
    "mysql-result-sink": "mysql",
}


def _delivery_kind(plugin: str) -> str:
    """Map Delivery Plugin ids onto ResultsConfig kind discriminators."""

    try:
        return _DELIVERY_KIND_BY_PLUGIN[plugin]
    except KeyError as error:
        raise ValueError(f"unknown Delivery Plugin {plugin!r}") from error


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PluginDefinition(_StrictModel):
    name: str = Field(min_length=1)
    plugin: str = Field(min_length=1)
    config: dict[str, Any] = Field(default_factory=dict)
    criticality: str = "required"

    @model_validator(mode="after")
    def validate_criticality(self) -> "PluginDefinition":
        if self.criticality not in {"required", "optional"}:
            raise ValueError("plugin criticality must be required or optional")
        return self


class FactStoreDefinition(_StrictModel):
    database: Path
    queue_size: int = Field(default=1000, gt=0)
    batch_size: int = Field(default=200, gt=0)
    flush_interval_s: float = Field(default=0.2, gt=0)


class BenchmarkChassisDefinition(_StrictModel):
    seed: int = 2024
    quality: QualityConfig = Field(default_factory=QualityConfig)
    fact_store: FactStoreDefinition


class BenchmarkDefinition(_StrictModel):
    benchmark: BenchmarkChassisDefinition
    plugins: tuple[PluginDefinition, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_names(self) -> "BenchmarkDefinition":
        names = [item.name for item in self.plugins]
        if len(names) != len(set(names)):
            raise ValueError("plugin names must be unique")
        return self


def _one(instances: tuple[PluginInstance, ...], kind: str) -> PluginInstance:
    matches = tuple(item for item in instances if item.kind == kind)
    if len(matches) != 1:
        raise ValueError(
            f"Benchmark Definition requires exactly one {kind!r} plugin, got {len(matches)}"
        )
    return matches[0]


def _plugins(instances: tuple[PluginInstance, ...], kind: str) -> tuple[PluginInstance, ...]:
    return tuple(item for item in instances if item.kind == kind)


def compile_definition(definition: BenchmarkDefinition) -> EffectiveConfig:
    """Compile one new Definition into the Chassis's internal typed run input."""

    registry = plugin_registry()
    context = DefinitionCompileContext(definition.benchmark.fact_store.database)
    instances = tuple(
        registry.create(
            registry.resolve_plugin(item.plugin).kind,
            item.plugin,
            item.config,
            context=context,
            instance_name=item.name,
            criticality=item.criticality,
        ).with_order(order)
        for order, item in enumerate(definition.plugins)
    )
    dataset_instance = _one(instances, "dataset")
    dataset = dataset_instance.provider
    workload_instance = _one(instances, "workload")
    workload = workload_instance.provider
    if not isinstance(workload, WorkloadCompilation):
        raise TypeError("workload Plugin did not return the typed Workload Host Contract")
    protocol_instance = _one(instances, "protocol")
    protocol = protocol_instance.provider
    if not isinstance(protocol, ProtocolProvider):
        raise TypeError("protocol Plugin did not return the typed Protocol Host Contract")
    target = protocol.target

    selection_instance = _one(instances, "selection")
    selection_provider = selection_instance.provider
    if not isinstance(selection_provider, SelectionCompilation):
        raise TypeError("selection Plugin did not return the typed Selection Host Contract")
    selection = selection_provider.config
    trials = workload.trials
    warmup = workload.warmup
    cancellation = workload.cancel
    retry = workload.retry

    reporter_instances = _plugins(instances, "reporter")
    exporter_instances = _plugins(instances, "exporter")
    sink_instances = _plugins(instances, "result-sink")
    telemetry_instances = _plugins(instances, "telemetry")
    analyzer_instances = _plugins(instances, "analyzer")
    reporters = tuple(
        TypeAdapter(ReporterPluginConfig).validate_python(
            {"kind": _delivery_kind(item.plugin), **dict(item.config)}
        )
        for item in reporter_instances
    )
    exporters = tuple(
        TypeAdapter(ExporterPluginConfig).validate_python(
            {"kind": _delivery_kind(item.plugin), **dict(item.config)}
        )
        for item in exporter_instances
    )
    sinks = tuple(
        TypeAdapter(ResultSinkPluginConfig).validate_python(
            {"kind": _delivery_kind(item.plugin), **dict(item.config)}
        )
        for item in sink_instances
    )
    results = ResultsConfig(
        database=definition.benchmark.fact_store.database,
        queue_size=definition.benchmark.fact_store.queue_size,
        batch_size=definition.benchmark.fact_store.batch_size,
        flush_interval_s=definition.benchmark.fact_store.flush_interval_s,
        reporters=reporters,
        exporters=exporters,
        sinks=sinks,
    )
    config = EffectiveConfig(
        seed=definition.benchmark.seed,
        target=target,
        dataset=dataset,
        selection=selection,
        trials=trials,
        warmup=warmup,
        cancel=cancellation,
        retry=retry,
        quality=definition.benchmark.quality,
        results=results,
    )
    object.__setattr__(config, "_workload_compilation", workload)
    object.__setattr__(config, "_protocol_provider", protocol)
    object.__setattr__(config, "_reporter_bindings", reporter_instances)
    object.__setattr__(config, "_exporter_bindings", exporter_instances)
    object.__setattr__(config, "_sink_bindings", sink_instances)
    object.__setattr__(config, "_telemetry_bindings", telemetry_instances)
    object.__setattr__(config, "_analyzer_bindings", analyzer_instances)
    return config.attach_plugin_provenance(tuple(item.manifest() for item in instances))


def compile_mapping(data: Mapping[str, object]) -> EffectiveConfig:
    if any(key in data for key in ("target", "dataset", "trials", "results", "warmup")):
        raise ValueError("legacy plugin-shaped configuration is retired; use benchmark.plugins")
    return compile_definition(BenchmarkDefinition.model_validate(data))
