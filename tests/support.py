from __future__ import annotations

from pydantic import TypeAdapter

from perf_benchmark.config.models import EffectiveConfig, TrialPlannerPluginConfig
from perf_benchmark.plugin_contracts import (
    WorkloadCompilation,
    canonical_workload_from_trials,
    private_component_manifest,
)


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
    config.attach_plugin_provenance(
        (
            {
                "name": "test-workload",
                "plugin": f"builtin/{workload.kind}",
                "version": "1",
                "provides": ("workload",),
                "criticality": "required",
            },
        ),
        ({"contract": "workload", "activation": "test-workload"},),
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
