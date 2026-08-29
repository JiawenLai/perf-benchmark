from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from perf_benchmark.config.benchmark_definition import (
    BenchmarkChassisDefinition,
    BenchmarkCompilation,
    FactStoreDefinition,
)
from perf_benchmark.config.models import (
    DatasetConfig,
    FixedActiveSessionsTrialsConfig,
    RequestRetryConfig,
    ResponseCancellationConfig,
    ResultsConfig,
    SessionRequestRateTrialsConfig,
    TargetConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.results.quality_config import QualityConfig
from perf_benchmark.plugins.host.contracts import (
    DefinitionCompileContext,
    SelectionCompilation,
    WorkloadCompilation,
    canonical_workload_from_trials,
    private_component_manifest,
)
from perf_benchmark.plugins.host.registry import PluginInstance, plugin_registry
from perf_benchmark.engine.policy_binding import PolicyBinding


class _TestBenchmarkInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int = 2024
    target: TargetConfig
    dataset: DatasetConfig
    selection: SelectionConfigModel = Field(default_factory=SelectionConfigModel)
    trials: TrialPlannerPluginConfig
    warmup: WarmupPlannerPluginConfig | None = None
    cancel: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None
    quality: QualityConfig = Field(default_factory=QualityConfig)
    results: ResultsConfig

    @model_validator(mode="after")
    def validate_unit_kind(self):
        session_trial = isinstance(
            self.trials,
            (FixedActiveSessionsTrialsConfig, SessionRequestRateTrialsConfig),
        )
        if not session_trial and self.warmup is not None and self.warmup.kind == "first-turn":
            raise ValueError("warmup.kind='first-turn' requires a Session Trial")
        if (
            session_trial
            and self.warmup is not None
            and self.warmup.kind in {"request-count", "request-ratio"}
        ):
            raise ValueError("request-count/request-ratio warmup requires independent Trials")
        return self


def dataset_plugin(plugin: str, **config: object) -> PluginInstance:
    return plugin_registry().create(
        "dataset",
        plugin,
        config,
        context=DefinitionCompileContext(Path("test-results.db")),
        instance_name="test-dataset",
    )


def compile_preparation_dataset(plugin: str, config: object) -> PluginInstance:
    values = config.model_dump(mode="python", exclude_none=True)
    values.pop("unit_kind", None)
    values.pop("analysis", None)
    tokenizer = values.get("tokenizer")
    if isinstance(tokenizer, Path):
        values["tokenizer"] = {"path": tokenizer}
    if plugin == "generated-dataset":
        values.pop("split", None)
    return dataset_plugin(plugin, **values)


def _compile_test_benchmark(
    config: _TestBenchmarkInput,
    *,
    dataset_instance: PluginInstance | None = None,
) -> BenchmarkCompilation:
    workload = canonical_workload_from_trials(config.trials)
    compilation = WorkloadCompilation(
        workload=workload,
        trials=config.trials,
        warmup=config.warmup,
        cancel=config.cancel,
        retry=config.retry,
        component_manifest=private_component_manifest(workload, config.trials, config.warmup),
    )
    context = DefinitionCompileContext(config.results.database)
    protocol_instance = plugin_registry().create(
        "protocol",
        config.target.protocol.kind,
        {
            "base_url": config.target.base_url,
            "model": config.target.model,
            **config.target.protocol.model_dump(mode="json", exclude={"kind"}),
            "middlewares": config.target.middlewares,
            "observers": config.target.observers,
            "server_diagnostics": config.target.server_diagnostics,
            "extra_headers": config.target.extra_headers,
            "extra_body": config.target.extra_body,
        },
        context=context,
        instance_name=config.target.protocol.kind,
    )
    if dataset_instance is None:
        dataset_instance = plugin_registry().create(
            "dataset",
            "generated-dataset",
            config.dataset.model_dump(mode="json", exclude_none=True),
            context=context,
            instance_name="test-dataset",
        )
    instances = [
        dataset_instance,
        PluginInstance.builtin(
            name="test-selection",
            plugin="selection",
            kind="selection",
            provider=SelectionCompilation(config.selection),
            config=config.selection.model_dump(mode="json", exclude_none=True),
        ),
        PluginInstance.builtin(
            name="test-workload",
            plugin=workload.kind,
            kind="workload",
            provider=compilation,
            config=compilation.identity,
        ),
        protocol_instance,
    ]
    for item in config.results.reporters:
        instances.append(
            plugin_registry().create(
                "reporter",
                f"{item.kind}-reporter",
                item.model_dump(mode="json", exclude={"kind"}),
                context=context,
                instance_name=f"{item.kind}-reporter",
            )
        )
    for item in config.results.exporters:
        instances.append(
            plugin_registry().create(
                "exporter",
                f"{item.kind}-exporter",
                item.model_dump(mode="json", exclude={"kind"}),
                context=context,
                instance_name=f"{item.kind}-exporter",
            )
        )
    for item in config.results.sinks:
        instances.append(
            plugin_registry().create(
                "result-sink",
                f"{item.kind}-result-sink",
                item.model_dump(mode="json", exclude={"kind"}),
                context=context,
                instance_name=f"{item.kind}-result-sink",
            )
        )
    chassis = BenchmarkChassisDefinition(
        seed=config.seed,
        quality=config.quality,
        fact_store=FactStoreDefinition(
            database=config.results.database,
            queue_size=config.results.queue_size,
            batch_size=config.results.batch_size,
            flush_interval_s=config.results.flush_interval_s,
        ),
    )
    return BenchmarkCompilation(
        chassis,
        tuple(instance.with_order(order) for order, instance in enumerate(instances)),
    )


def configured_benchmark(**values) -> BenchmarkCompilation:
    dataset_definition = values.get("dataset")
    dataset_instance = None
    if isinstance(dataset_definition, PluginInstance):
        dataset_instance = dataset_definition
        values["dataset"] = dataset_instance.provider.config
    return _compile_test_benchmark(
        _TestBenchmarkInput(**values),
        dataset_instance=dataset_instance,
    )


def validated_benchmark(value) -> BenchmarkCompilation:
    values = dict(value)
    dataset_instance = values.get("dataset")
    if isinstance(dataset_instance, PluginInstance):
        values["dataset"] = dataset_instance.provider.config
    else:
        dataset_instance = None
    return _compile_test_benchmark(
        _TestBenchmarkInput.model_validate(values),
        dataset_instance=dataset_instance,
    )


def workload_compilation_for(workload) -> WorkloadCompilation:
    """Build an explicit typed handoff for scheduling unit tests."""
    kind = workload.kind
    if kind == "fixed-concurrency":
        trials = {
            "kind": "closed-loop",
            "concurrencies": workload.concurrency,
            "measured_candidates_count": 1,
        }
    elif kind == "request-rate":
        trials = {
            "kind": "open-loop",
            "request_rate": workload.request_rate,
            "arrival": workload.arrival,
            "burstiness": workload.burstiness,
            "concurrencies": workload.max_in_flight_requests,
            "measured_candidates_count": 1,
        }
    elif kind == "historical-replay":
        trials = {
            "kind": "historical",
            "time_scale": workload.time_scale,
            "concurrencies": workload.max_in_flight_requests,
            "measured_candidates_count": 1,
        }
    elif kind == "fixed-active-sessions":
        values = workload.model_dump(mode="json")
        values.pop("drain_timeout_s", None)
        values.pop("duration_s", None)
        trials = {"kind": "fixed-active-sessions", **values, "measured_candidates_count": 1}
    elif kind == "session-request-rate":
        values = workload.model_dump(mode="json")
        values.pop("drain_timeout_s", None)
        values.pop("duration_s", None)
        trials = {"kind": "session-request-rate", **values, "measured_candidates_count": 1}
    else:
        raise TypeError(kind)
    planner = TypeAdapter(TrialPlannerPluginConfig).validate_python(trials)
    return WorkloadCompilation(
        workload=workload,
        trials=planner,
        warmup=None,
        cancel=None,
        retry=None,
        component_manifest=private_component_manifest(workload, planner, None),
    )


def runtime_binding(
    name: str,
    contract: str,
    *,
    provider: object | None = None,
    plugin: str | None = None,
    version: str = "1",
    config: dict[str, object] | None = None,
    criticality: str = "required",
    capabilities: dict[str, object] | None = None,
    order: int = 0,
) -> PluginInstance:
    return PluginInstance.builtin(
        name=name,
        plugin=plugin,
        kind=contract,
        provider=object() if provider is None else provider,
        version=version,
        config={} if config is None else config,
        criticality=criticality,
        capabilities=capabilities,
        order=order,
    )


def policy_binding(name: str, *, category: str = "workload-controller") -> PolicyBinding:
    return PolicyBinding(category, name, {}, None)
