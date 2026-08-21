"""Public Benchmark Definition and its Chassis compiler."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from perf_benchmark.config.models import (
    DatasetConfig,
    EffectiveConfig,
    ExporterPluginConfig,
    ReporterPluginConfig,
    ResultSinkPluginConfig,
    ResultsConfig,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TargetConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginActivation
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.results.quality_config import QualityConfig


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
    selection: SelectionConfigModel = Field(default_factory=SelectionConfigModel)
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


_WORKLOAD_KIND = {
    "builtin/fixed-concurrency": "closed-loop",
    "builtin/request-rate": "open-loop",
    "builtin/historical-replay": "historical",
    "builtin/fixed-active-sessions": "fixed-active-sessions",
    "builtin/session-request-rate": "session-request-rate",
}
_PROTOCOL_KIND = {
    "builtin/openai-chat": "openai-chat",
    "builtin/openai-responses": "openai-responses",
    "builtin/openai-completions": "openai-completions",
    "builtin/openai-embeddings": "openai-embeddings",
    "builtin/openai-rerank": "openai-rerank",
    "builtin/openai-audio": "openai-audio",
    "builtin/openai-multimodal": "openai-multimodal",
    "builtin/mistral-chat": "mistral-chat",
    "builtin/kts": "kts",
    "builtin/mindie": "mindie",
}


def _provider(
    activations: tuple[PluginActivation, ...], contract: str
) -> PluginActivation:
    providers = tuple(item for item in activations if contract in item.provides)
    if len(providers) != 1:
        raise ValueError(
            f"Benchmark Definition requires exactly one {contract!r} Plugin Activation, "
            f"got {len(providers)}"
        )
    return providers[0]


def _providers(
    activations: tuple[PluginActivation, ...], contract: str
) -> tuple[PluginActivation, ...]:
    return tuple(item for item in activations if contract in item.provides)


def compile_definition(definition: BenchmarkDefinition) -> EffectiveConfig:
    """Compile one new Definition into the Chassis's internal typed run input."""

    catalog = IndependentPluginCatalog()
    catalog.discover_entry_points()
    catalog.freeze()
    activations = tuple(
        catalog.activate(item.model_dump(mode="python")) for item in definition.activations
    )
    for activation in activations:
        factory = activation.factory
        if not callable(factory):
            raise ValueError(f"Plugin {activation.plugin!r} has no executable factory")
        if factory(activation.config) is None:
            raise ValueError(f"Plugin {activation.plugin!r} factory returned no executable")
    bindings = catalog.bindings(
        activations,
        {
            "dataset": (1, 1),
            "workload": (1, 1),
            "protocol": (1, 1),
            "selection": (0, 1),
            "telemetry": (0, None),
            "analyzer": (0, None),
            "exporter": (0, None),
            "reporter": (0, None),
            "result-sink": (0, None),
        },
    )
    dataset_activation = _provider(activations, "dataset")
    workload_activation = _provider(activations, "workload")
    protocol_activation = _provider(activations, "protocol")
    dataset_payload = dict(dataset_activation.config)
    if dataset_payload.get("work_dir") is None:
        dataset_payload["work_dir"] = str(
            definition.benchmark.fact_store.database.parent / "prepared"
        )
    dataset = DatasetConfig.model_validate(dataset_payload)

    workload_plugin = workload_activation.plugin
    try:
        trial_kind = _WORKLOAD_KIND[workload_plugin]
    except KeyError as error:
        raise ValueError(f"unknown workload Plugin {workload_plugin!r}") from error
    workload_config = dict(workload_activation.config)
    cancellation_payload = workload_config.pop("cancel", None)
    retry_payload = workload_config.pop("retry", None)
    cancellation = (
        None
        if cancellation_payload is None
        else ResponseCancellationConfig.model_validate(
            cancellation_payload, context={"normalized_duration_ns": True}
        )
    )
    retry = (
        None
        if retry_payload is None
        else RequestRetryConfig.model_validate(
            retry_payload, context={"normalized_duration_ns": True}
        )
    )
    if workload_plugin == "builtin/fixed-concurrency":
        workload_config.setdefault("concurrencies", workload_config.pop("concurrency", None))
    if workload_plugin in {"builtin/request-rate", "builtin/historical-replay"}:
        workload_config.setdefault("concurrencies", workload_config.pop("safety_cap", "unlimited"))
    if workload_plugin == "builtin/request-rate":
        workload_config.setdefault("max_duration", workload_config.pop("duration_s", None))
    if workload_plugin == "builtin/historical-replay":
        workload_config.setdefault("max_duration", workload_config.pop("duration_s", None))
    if workload_plugin == "builtin/fixed-active-sessions":
        workload_config.setdefault("max_duration", workload_config.pop("duration_s", None))
    if workload_plugin == "builtin/session-request-rate":
        workload_config.setdefault("max_duration", workload_config.pop("duration_s", None))
    workload_config.pop("duration_s", None)
    workload_payload = {"kind": trial_kind, **workload_config}
    warmup_payload = workload_payload.pop("warmup", None)
    trials = TypeAdapter(TrialPlannerPluginConfig).validate_python(workload_payload)
    warmup = (
        None
        if warmup_payload is None
        else TypeAdapter(WarmupPlannerPluginConfig).validate_python(warmup_payload)
    )

    protocol_plugin = protocol_activation.plugin
    try:
        protocol_name = _PROTOCOL_KIND[protocol_plugin]
    except KeyError as error:
        raise ValueError(f"unknown protocol Plugin {protocol_plugin!r}") from error
    target_payload = dict(protocol_activation.config)
    protocol_payload = {
        "kind": protocol_name,
        "endpoint": target_payload.pop("endpoint", None),
        "stream": target_payload.pop("stream", True),
        "timeout_s": target_payload.pop("timeout_s", 21600),
        "api_key_strategy": target_payload.pop("api_key_strategy", "round-robin"),
        "api_key_weights": target_payload.pop("api_key_weights", None),
    }
    protocol_payload = {key: value for key, value in protocol_payload.items() if value is not None}
    target = TargetConfig(
        base_url=target_payload.pop("base_url"),
        model=target_payload.pop("model", ""),
        protocol=protocol_payload,
        extra_headers=target_payload.pop("extra_headers", {}),
        extra_body=target_payload.pop("extra_body", {}),
    )
    if target_payload:
        raise ValueError(
            f"unknown target Plugin config fields: {sorted(target_payload)!r}"
        )

    selection_activation = next(iter(_providers(activations, "selection")), None)
    selection = (
        definition.benchmark.selection
        if selection_activation is None
        else SelectionConfigModel.model_validate(selection_activation.config)
    )
    reporters = tuple(
        TypeAdapter(ReporterPluginConfig).validate_python(item.config)
        for item in _providers(activations, "reporter")
    )
    exporters = tuple(
        TypeAdapter(ExporterPluginConfig).validate_python(item.config)
        for item in _providers(activations, "exporter")
    )
    sinks = tuple(
        TypeAdapter(ResultSinkPluginConfig).validate_python(item.config)
        for item in _providers(activations, "result-sink")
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
    return config.attach_plugin_provenance(
        tuple(item.as_dict() for item in activations),
        tuple(item.as_dict() for item in bindings),
    )


def compile_mapping(data: Mapping[str, object]) -> EffectiveConfig:
    if any(key in data for key in ("target", "dataset", "trials", "results", "warmup")):
        raise ValueError(
            "legacy plugin-shaped configuration is retired; use benchmark.activations"
        )
    return compile_definition(BenchmarkDefinition.model_validate(data))
