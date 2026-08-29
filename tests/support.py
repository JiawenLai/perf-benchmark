from __future__ import annotations

from pydantic import TypeAdapter

from perf_benchmark.config.models import EffectiveConfig, TrialPlannerPluginConfig
from perf_benchmark.plugins.host.contracts import (
    WorkloadCompilation,
    canonical_workload_from_trials,
    private_component_manifest,
)
from perf_benchmark.plugins.host.activation import PluginBinding
from perf_benchmark.plugins.host.catalog import frozen_catalog
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext
from perf_benchmark.engine.policy_binding import PolicyBinding


def _attach_workload(config: EffectiveConfig) -> EffectiveConfig:
    workload = canonical_workload_from_trials(config.trials)
    compilation = WorkloadCompilation(
        workload=workload,
        trials=config.trials,
        warmup=config.warmup,
        cancel=config.cancel,
        retry=config.retry,
        component_manifest=private_component_manifest(
            workload, config.trials, config.warmup
        ),
    )
    object.__setattr__(config, "_workload_compilation", compilation)
    catalog = frozen_catalog()
    protocol_activation = catalog.activate(
        {
            "name": config.target.protocol.kind,
            "plugin": f"{config.target.protocol.kind}",
            "config": {
                "base_url": config.target.base_url,
                "model": config.target.model,
                **config.target.protocol.model_dump(mode="json", exclude={"kind"}),
                "extra_headers": config.target.extra_headers,
                "extra_body": config.target.extra_body,
            },
        },
        expected_scope="run",
    )
    provider = catalog.bind(
        protocol_activation, "protocol", DefinitionCompileContext(config.results.database)
    ).provider
    object.__setattr__(config, "_protocol_provider", provider)
    config.attach_plugin_provenance(
        (
            {
                "name": "test-workload",
                "plugin": f"{workload.kind}",
                "version": "1",
                "provides": ("workload",),
                "criticality": "required",
            },
            protocol_activation.as_dict(),
        ),
        (
            {"contract": "workload", "activation": "test-workload"},
            {"contract": "protocol", "activation": config.target.protocol.kind},
        ),
    )
    return config


def configured_effective_config(**values) -> EffectiveConfig:
    return _attach_workload(EffectiveConfig(**values))


def validated_effective_config(value) -> EffectiveConfig:
    return _attach_workload(EffectiveConfig.model_validate(value))


def workload_compilation_for(workload) -> WorkloadCompilation:
    """Build an explicit typed handoff for scheduling unit tests."""
    kind = workload.kind
    if kind == "fixed-concurrency":
        trials = {"kind": "closed-loop", "concurrencies": workload.concurrency,
                  "measured_candidates_count": 1}
    elif kind == "request-rate":
        trials = {"kind": "open-loop", "request_rate": workload.request_rate,
                  "arrival": workload.arrival, "burstiness": workload.burstiness,
                  "concurrencies": workload.max_in_flight_requests,
                  "measured_candidates_count": 1}
    elif kind == "historical-replay":
        trials = {"kind": "historical", "time_scale": workload.time_scale,
                  "concurrencies": workload.max_in_flight_requests,
                  "measured_candidates_count": 1}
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
) -> PluginBinding:
    return PluginBinding.synthetic(
        name=name,
        plugin=plugin,
        contract=contract,
        provider=object() if provider is None else provider,
        version=version,
        config={} if config is None else config,
        criticality=criticality,
        capabilities=capabilities,
        order=order,
    )


def policy_binding(name: str, *, category: str = "workload-controller") -> PolicyBinding:
    return PolicyBinding(category, name, {}, None)
