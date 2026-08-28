"""Public Benchmark Definition and its Chassis compiler."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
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
from perf_benchmark.plugins.host.catalog import (
    frozen_catalog,
)
from perf_benchmark.plugins.host.activation import ContractBinding, PluginActivation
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


class ActivationDefinition(_StrictModel):
    name: str = Field(min_length=1)
    plugin: str = Field(min_length=1)
    config: dict[str, Any] = Field(default_factory=dict)
    criticality: str = "required"

    @model_validator(mode="after")
    def validate_criticality(self) -> "ActivationDefinition":
        if self.criticality not in {"required", "optional"}:
            raise ValueError("activation criticality must be required or optional")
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
    activations: tuple[ActivationDefinition, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_names(self) -> "BenchmarkDefinition":
        names = [item.name for item in self.activations]
        if len(names) != len(set(names)):
            raise ValueError("activation names must be unique")
        return self


def _bound_activation(
    activations: tuple[PluginActivation, ...],
    bindings: tuple[ContractBinding, ...],
    contract: str,
) -> PluginActivation:
    contract_bindings = tuple(item for item in bindings if item.contract == contract)
    if len(contract_bindings) != 1:
        raise ValueError(
            f"Benchmark Definition requires exactly one {contract!r} Plugin Activation, "
            f"got {len(contract_bindings)}"
        )
    activation_name = contract_bindings[0].activation_name
    return next(item for item in activations if item.name == activation_name)


def _providers(
    activations: tuple[PluginActivation, ...], contract: str
) -> tuple[PluginActivation, ...]:
    return tuple(item for item in activations if contract in item.provides)


def compile_definition(definition: BenchmarkDefinition) -> EffectiveConfig:
    """Compile one new Definition into the Chassis's internal typed run input."""

    catalog = frozen_catalog()
    required_contracts = {"dataset", "workload", "protocol", "selection"}
    activations = tuple(
        catalog.activate(
            item.model_dump(mode="python"),
            expected_scope=(
                "run"
                if required_contracts.intersection(catalog.resolve(item.plugin).provides)
                else None
            ),
        )
        for item in definition.activations
    )
    bindings = catalog.bindings(
        activations,
        {
            "dataset": (1, 1),
            "workload": (1, 1),
            "protocol": (1, 1),
            "selection": (1, 1),
            "exporter": (0, None),
            "reporter": (0, None),
            "result-sink": (0, None),
            "telemetry": (0, None),
            "analyzer": (0, None),
        },
    )
    context = DefinitionCompileContext(definition.benchmark.fact_store.database)
    dataset_activation = _bound_activation(activations, bindings, "dataset")
    dataset = catalog.create_provider(dataset_activation, "dataset", context)
    workload_activation = _bound_activation(activations, bindings, "workload")
    workload = catalog.create_provider(workload_activation, "workload", context)
    if not isinstance(workload, WorkloadCompilation):
        raise TypeError("workload Plugin did not return the typed Workload Host Contract")
    protocol_activation = _bound_activation(activations, bindings, "protocol")
    protocol = catalog.create_provider(protocol_activation, "protocol", context)
    if not isinstance(protocol, ProtocolProvider):
        raise TypeError("protocol Plugin did not return the typed Protocol Host Contract")
    target = protocol.target

    required_names = {
        dataset_activation.name,
        workload_activation.name,
        protocol_activation.name,
    }

    selection_activation = _bound_activation(activations, bindings, "selection")
    selection_provider = catalog.create_provider(selection_activation, "selection", context)
    if not isinstance(selection_provider, SelectionCompilation):
        raise TypeError("selection Plugin did not return the typed Selection Host Contract")
    selection = selection_provider.config
    required_names.add(selection_activation.name)

    trials = workload.trials
    warmup = workload.warmup
    cancellation = workload.cancel
    retry = workload.retry

    reporter_activations = _providers(activations, "reporter")
    exporter_activations = _providers(activations, "exporter")
    sink_activations = _providers(activations, "result-sink")
    telemetry_activations = _providers(activations, "telemetry")
    analyzer_activations = _providers(activations, "analyzer")
    reporters = tuple(
        TypeAdapter(ReporterPluginConfig).validate_python(
            {"kind": _delivery_kind(item.plugin), **dict(item.config)}
        )
        for item in reporter_activations
    )
    reporter_definitions = tuple(
        catalog.create_provider(item, "reporter", context) for item in reporter_activations
    )
    exporters = tuple(
        TypeAdapter(ExporterPluginConfig).validate_python(
            {"kind": _delivery_kind(item.plugin), **dict(item.config)}
        )
        for item in exporter_activations
    )
    exporter_definitions = tuple(
        catalog.create_provider(item, "exporter", context) for item in exporter_activations
    )
    sinks = tuple(
        TypeAdapter(ResultSinkPluginConfig).validate_python(
            {"kind": _delivery_kind(item.plugin), **dict(item.config)}
        )
        for item in sink_activations
    )
    sink_definitions = tuple(
        catalog.create_provider(item, "result-sink", context) for item in sink_activations
    )
    telemetry_definitions = tuple(
        catalog.create_provider(item, "telemetry", context) for item in telemetry_activations
    )
    analyzer_definitions = tuple(
        catalog.create_provider(item, "analyzer", context) for item in analyzer_activations
    )
    reporter_activations = tuple(
        replace(item, factory=provider)
        for item, provider in zip(reporter_activations, reporter_definitions)
    )
    exporter_activations = tuple(
        replace(item, factory=provider)
        for item, provider in zip(exporter_activations, exporter_definitions)
    )
    sink_activations = tuple(
        replace(item, factory=provider)
        for item, provider in zip(sink_activations, sink_definitions)
    )
    telemetry_activations = tuple(
        replace(item, factory=provider)
        for item, provider in zip(telemetry_activations, telemetry_definitions)
    )
    analyzer_activations = tuple(
        replace(item, factory=provider)
        for item, provider in zip(analyzer_activations, analyzer_definitions)
    )
    required_names.update(
        item.name
        for item in (
            *reporter_activations,
            *exporter_activations,
            *sink_activations,
            *telemetry_activations,
            *analyzer_activations,
        )
    )
    for activation in activations:
        if activation.name not in required_names:
            for contract in activation.provides:
                catalog.create_provider(activation, contract, context)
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
    object.__setattr__(config, "_reporter_activations", reporter_activations)
    object.__setattr__(config, "_exporter_activations", exporter_activations)
    object.__setattr__(config, "_sink_activations", sink_activations)
    object.__setattr__(config, "_telemetry_activations", telemetry_activations)
    object.__setattr__(config, "_analyzer_activations", analyzer_activations)
    return config.attach_plugin_provenance(
        tuple(item.as_dict() for item in activations),
        tuple(item.as_dict() for item in bindings),
    )


def compile_mapping(data: Mapping[str, object]) -> EffectiveConfig:
    if any(key in data for key in ("target", "dataset", "trials", "results", "warmup")):
        raise ValueError("legacy plugin-shaped configuration is retired; use benchmark.activations")
    return compile_definition(BenchmarkDefinition.model_validate(data))
