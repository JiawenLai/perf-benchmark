from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel

from perf_benchmark.application.composition.assembly import PluginGraph
from perf_benchmark.engine.resolution.workload import (
    ResolutionPlan,
    binding_categories,
    ordered_bindings,
    resolve_workload,
)
from perf_benchmark.scheduling.specs import (
    AppendActualOutputContextConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import ExhaustionPolicy, ReadyDispatch
from perf_benchmark.plugins.host.activation import PluginActivation
from perf_benchmark.application.preparation.workload_feed import WorkloadFeed
from perf_benchmark.engine.policies.cancellation import CancellationPlan
from perf_benchmark.engine.policies.retry import RequestRetryPlan, RetryPolicy
from perf_benchmark.engine.policies.arrival import RequestRateArrival
from perf_benchmark.engine.policies.session import (
    AppendActualOutputPolicy,
    DistributionThinkTime,
    FixedSessionArrivalRateAdmission,
    WeightedReadyVsNewAdmission,
)
from perf_benchmark.engine.kernel.trial import (
    NotApplicablePolicy,
    ResolvedSchedulingPolicy,
    TrialInput,
    TrialLimits,
    ReadySelectionPolicy,
)
from perf_benchmark.core.randomness import SchedulingRandomness
from perf_benchmark.plugins.host.contracts import WorkloadCompilation
from perf_benchmark.config.models import RequestRetryConfig, ResponseCancellationConfig

_LOG = logging.getLogger(__name__)

SchedulingWorkload = (
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig
)


@dataclass(frozen=True, slots=True)
class SchedulingResolution:
    # One frozen interpretation of a workload and its plugin bindings.

    workload_kind: str
    plan: ResolutionPlan
    bindings: tuple[PluginActivation, ...]
    workload: SchedulingWorkload
    cancellation: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None

    def apply_to(self, graph: PluginGraph) -> PluginGraph:
        # Scheduling Components belong to the Workload Plugin, not the public graph.
        workload = next(
            (binding for binding in self.bindings if binding.category == "workload"),
            None,
        )
        if workload is None:
            raise ValueError("SchedulingResolution requires a Workload binding")
        return graph.with_slot_bindings({"workload": (workload,)})


def resolve_trial_input(
    run_id: str,
    trial_id: str,
    feed: WorkloadFeed,
    resolution: SchedulingResolution,
    *,
    global_seed: int,
    trial_identity: str,
) -> TrialInput:
    _LOG.info(
        "trial_input_resolution_begin run_id=%s trial_id=%s workload=%s trial_identity=%s",
        run_id,
        trial_id,
        resolution.workload_kind,
        trial_identity,
    )
    plan = resolution.plan
    frozen_workload = resolution.workload
    assert frozen_workload is not None
    bindings = _resolved_bindings(plan, resolution)
    arrival, admission, ready, think, context, error, context_bytes, randomness = (
        _policy_components(
            frozen_workload, plan, bindings, global_seed=global_seed, trial_identity=trial_identity
        )
    )
    policy = ResolvedSchedulingPolicy(
        bindings,
        arrival,
        admission,
        ready,
        think,
        context,
        error,
        max_active_sessions=plan.max_active_sessions,
        session_options=plan.session_options,
        randomness=randomness,
        retry_plan=RequestRetryPlan(
            RetryPolicy(
                resolution.retry.max_retries,
                tuple(resolution.retry.reasons),
                resolution.retry.backoff,
            ),
            global_seed,
            trial_identity,
        )
        if resolution.retry is not None
        else None,
    )
    prefetch_units, prefetch_bytes = feed.plan.max_units, feed.plan.max_bytes
    if not isinstance(plan.max_in_flight, int):
        raise ValueError("unlimited scheduling requires a frozen Trial Allocation bound")
    limits = TrialLimits(
        plan.max_in_flight,
        plan.max_active_sessions,
        prefetch_units,
        prefetch_bytes,
        context_bytes,
        session_supply_count=(feed.plan.rank_count if plan.max_active_sessions > 0 else None),
        session_supply_cycle=(
            frozen_workload.on_exhaustion is ExhaustionPolicy.CYCLE
            if plan.max_active_sessions > 0
            else False
        ),
    )
    trial_input = TrialInput(
        run_id,
        trial_id,
        feed,
        policy,
        None if plan.duration_s is None else int(plan.duration_s * 1e9),
        int(frozen_workload.drain_timeout_s * 1e9),
        limits,
        cancellation_plan=CancellationPlan(
            resolution.cancellation,
            global_seed,
            trial_identity,
        )
        if resolution.cancellation is not None
        else None,
    )
    _LOG.info(
        "trial_input_resolution_complete run_id=%s trial_id=%s max_in_flight=%s "
        "max_active_sessions=%s prefetch_units=%s prefetch_bytes=%s",
        run_id,
        trial_id,
        limits.max_in_flight,
        limits.max_active_sessions,
        prefetch_units,
        prefetch_bytes,
    )
    return trial_input


def _resolved_bindings(
    plan: ResolutionPlan,
    resolution: SchedulingResolution,
) -> tuple[PluginActivation, ...]:
    sources = {
        binding.category: binding
        for binding in resolution.bindings
        if binding.category in binding_categories(plan)
    }
    missing = set(binding_categories(plan)).difference(sources)
    if missing:
        raise ValueError(
            f"Scheduling Resolution is missing private Component(s): {sorted(missing)!r}"
        )
    private = ordered_bindings(plan, sources, identity_items=plan.identity_items)
    workload = next(
        (binding for binding in resolution.bindings if binding.category == "workload"),
        None,
    )
    if workload is None:
        raise ValueError("Scheduling Resolution is missing the complete Workload binding")
    return (replace(workload, order=0),) + tuple(
        replace(binding, order=index + 1) for index, binding in enumerate(private)
    )


def _policy_components(
    workload: SchedulingWorkload,
    plan: ResolutionPlan,
    bindings: tuple[PluginActivation, ...],
    *,
    global_seed: int,
    trial_identity: str,
) -> tuple[Any, Any, Any, Any, Any, Any, int, SchedulingRandomness | None]:
    unused = NotApplicablePolicy
    arrival_binding = _binding(bindings, "arrival-policy")
    arrival = _build_policy(arrival_binding, dict(arrival_binding.config), "arrival")
    admission_binding = (
        _binding(bindings, "admission-policy") if plan.admission_name is not None else None
    )
    admission = (
        _build_policy(
            admission_binding,
            _frozen_policy_config(admission_binding, plan.admission_config),
            "admission",
        )
        if admission_binding is not None and plan.admission_config is not None
        else unused("session-admission")
    )
    if plan.session_options is None:
        return (
            arrival,
            admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
            0,
            _bind_randomness(
                (arrival, admission), global_seed=global_seed, trial_identity=trial_identity
            ),
        )
    think_binding = _binding(bindings, "think-time-policy")
    context_binding = _binding(bindings, "context-policy")
    error_binding = _binding(bindings, "error-policy")
    context_config = _frozen_policy_config(context_binding, workload.context)
    think = _build_policy(
        think_binding,
        _frozen_policy_config(think_binding, workload.think_time),
        "think-time",
    )
    context = _build_policy(
        context_binding,
        context_config,
        "context",
    )
    context_bytes = 0
    if isinstance(context_config, AppendActualOutputContextConfig):
        if not isinstance(context, AppendActualOutputPolicy):
            raise TypeError(
                "append-actual-output context policy must return AppendActualOutputPolicy"
            )
        context_bytes = context.max_bytes
    ready_binding = _binding(bindings, "ready-selection-policy")
    ready = _build_policy(
        ready_binding,
        dict(ready_binding.config),
        "ready-selection",
    )
    randomness = _bind_randomness(
        (arrival, admission, ready, think), global_seed=global_seed, trial_identity=trial_identity
    )
    return (
        arrival,
        admission,
        ready,
        think,
        context,
        _build_policy(error_binding, dict(error_binding.config), "error"),
        context_bytes,
        randomness,
    )


def _binding(bindings: tuple[PluginActivation, ...], category: str) -> PluginActivation:
    return next(binding for binding in bindings if binding.category == category)


def _frozen_policy_config(binding: PluginActivation, configured: BaseModel) -> object:
    if binding.name == configured.kind:
        return type(configured).model_validate(
            dict(binding.config), context={"normalized_duration_ns": True}
        )
    return binding.config


def _build_policy(binding: PluginActivation, config: object, label: str) -> Any:
    if not callable(binding.factory):
        raise TypeError(f"{label} has no factory")
    return binding.factory(config)


def _bind_randomness(
    components: tuple[object, ...], *, global_seed: int, trial_identity: str
) -> SchedulingRandomness | None:
    needs_randomness = any(
        (isinstance(component, RequestRateArrival) and component.stochastic)
        or isinstance(component, (DistributionThinkTime, WeightedReadyVsNewAdmission))
        or (
            isinstance(component, FixedSessionArrivalRateAdmission)
            and component.arrival.value != "deterministic"
        )
        or (
            isinstance(component, ReadySelectionPolicy)
            and (
                component.mode is ReadyDispatch.RANDOM
                or component.session_reselection_probability not in {0.0, 1.0}
            )
        )
        for component in components
    )
    if not needs_randomness:
        return None
    randomness = SchedulingRandomness(global_seed, trial_identity)
    for component in components:
        if isinstance(component, RequestRateArrival) and component.stochastic:
            component.bind_randomness(randomness)
        elif isinstance(component, DistributionThinkTime | WeightedReadyVsNewAdmission):
            component.bind_randomness(randomness)
        elif isinstance(component, FixedSessionArrivalRateAdmission):
            if component.arrival.value != "deterministic":
                component.bind_randomness(randomness)
        elif isinstance(component, ReadySelectionPolicy) and (
            component.mode is ReadyDispatch.RANDOM
            or component.session_reselection_probability not in {0.0, 1.0}
        ):
            component.bind_randomness(randomness)
    return randomness


def resolve_scheduling_resolution(
    workload_compilation: WorkloadCompilation,
    *,
    plugin_graph: PluginGraph,
    workload_override: SchedulingWorkload | None = None,
) -> SchedulingResolution:
    workload = workload_compilation.workload if workload_override is None else workload_override
    resolution = resolve_workload(workload)
    workload_binding = plugin_graph.plugin("workload")
    return SchedulingResolution(
        workload.kind,
        resolution.plan,
        (replace(workload_binding, order=0),)
        + tuple(
            replace(item, order=index + 1) for index, item in enumerate(resolution.private_bindings)
        ),
        workload,
        workload_compilation.cancel,
        workload_compilation.retry,
    )
