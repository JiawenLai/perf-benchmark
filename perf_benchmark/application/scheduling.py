from __future__ import annotations

from dataclasses import dataclass, replace
from typing import NamedTuple

from pydantic import BaseModel

from perf_benchmark.application.components import PluginGraph, freeze_plugin_registries
from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    ARRIVAL_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    ERROR_POLICIES,
    READY_SELECTION_POLICIES,
    THINK_TIME_POLICIES,
    FixedActiveSessionsResolutionInput,
    IndependentResolutionInput,
    SessionRequestRateResolutionInput,
)
from perf_benchmark.scheduling.models import (
    AppendActualOutputContextConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import ExhaustionPolicy, ReadyDispatch
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.application.workload_feed import WorkloadFeed
from perf_benchmark.cancellation import CancellationPlan
from perf_benchmark.retry import RequestRetryPlan, RetryPolicy
from perf_benchmark.engine.arrival import RequestRateArrival
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    DistributionThinkTime,
    FixedSessionArrivalRateAdmission,
    WeightedReadyVsNewAdmission,
)
from perf_benchmark.engine.trial import (
    CapacityArrival,
    HistoricalArrival,
    NotApplicablePolicy,
    ResolvedSchedulingPolicy,
    SessionExecutionOptions,
    TrialInput,
    TrialLimits,
    ReadySelectionPolicy,
)
from perf_benchmark.scheduling.randomness import SchedulingRandomness
from perf_benchmark.config.models import RequestRetryConfig, ResponseCancellationConfig

SchedulingWorkload = (
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig
)


_ResolutionPlan = NamedTuple(
    "_ResolutionPlan",
    [
        ("arrival", CapacityArrival | RequestRateArrival | HistoricalArrival),
        ("max_in_flight", int | str),
        ("max_active_sessions", int),
        ("duration_s", float | None),
        ("identity_items", tuple[tuple[str, object], ...]),
        ("session_options", SessionExecutionOptions | None),
        ("ready_selection", ReadyDispatch | None),
        ("session_reselection_probability", float),
        ("admission_name", str | None),
        ("admission_config", BaseModel | None),
        ("admission_manifest", tuple[tuple[str, object], ...]),
    ],
)


@dataclass(frozen=True, slots=True)
class SchedulingResolution:
    # One frozen interpretation of a workload and its plugin bindings.

    workload_kind: str
    plan: _ResolutionPlan
    bindings: tuple[PluginBinding, ...]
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
    freeze_plugin_registries()
    plan = resolution.plan
    frozen_workload = resolution.workload
    assert frozen_workload is not None
    bindings = _resolved_bindings(plan, resolution)
    arrival, admission, ready, think, context, error, context_bytes, randomness = _policy_components(
        frozen_workload, plan, bindings, global_seed=global_seed, trial_identity=trial_identity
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
        session_supply_count=(
            feed.plan.rank_count
            if plan.max_active_sessions > 0
            else None
        ),
        session_supply_cycle=(
            frozen_workload.on_exhaustion is ExhaustionPolicy.CYCLE
            if plan.max_active_sessions > 0
            else False
        ),
    )
    return TrialInput(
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


def _resolution_plan(
    workload: SchedulingWorkload,
    resolved: object,
) -> _ResolutionPlan:
    expected = {
        FixedConcurrencyConfig: IndependentResolutionInput,
        RequestRateConfig: IndependentResolutionInput,
        HistoricalReplayConfig: IndependentResolutionInput,
        FixedActiveSessionsConfig: FixedActiveSessionsResolutionInput,
        SessionRequestRateConfig: SessionRequestRateResolutionInput,
    }[type(workload)]
    if not isinstance(resolved, expected):
        raise TypeError(f"{workload.kind} controller must return {expected.__name__}")
    if isinstance(resolved, IndependentResolutionInput):
        return _ResolutionPlan(
            resolved.arrival,
            resolved.max_in_flight,
            0,
            resolved.duration_s,
            resolved.identity_items,
            None,
            None,
            0.0,
            resolved.admission_name,
            workload,
            (),
        )
    identity = (
        ("max_in_flight_requests", resolved.max_in_flight),
        ("skip_first_turn", resolved.skip_first_turn),
        ("max_request_turns", resolved.max_request_turns),
    )
    options = SessionExecutionOptions(
        resolved.skip_first_turn,
        resolved.max_request_turns,
    )
    if isinstance(resolved, FixedActiveSessionsResolutionInput):
        return _ResolutionPlan(
            CapacityArrival(resolved.active_sessions, _duration_ns(resolved.duration_s)),
            resolved.max_in_flight,
            resolved.active_sessions,
            resolved.duration_s,
            identity
            + (
                ("active_sessions", resolved.active_sessions),
                ("ready_selection", resolved.ready_selection.value),
                (
                    "session_reselection_probability",
                    resolved.session_reselection_probability,
                ),
                ("duration_s", resolved.duration_s),
            ),
            options,
            resolved.ready_selection,
            resolved.session_reselection_probability,
            None,
            None,
            (),
        )
    return _ResolutionPlan(
        RequestRateArrival(
            resolved.request_rate, resolved.arrival, resolved.burstiness
        ),
        resolved.max_in_flight,
        resolved.max_active_sessions,
        resolved.duration_s,
        identity
        + (
            ("request_rate", resolved.request_rate),
            ("arrival", resolved.arrival.value),
            ("burstiness", resolved.burstiness),
            ("max_active_sessions", resolved.max_active_sessions),
            ("ready_selection", resolved.ready_selection.value),
            ("session_reselection_probability", resolved.session_reselection_probability),
            ("duration_s", resolved.duration_s),
        ),
        options,
        resolved.ready_selection,
        resolved.session_reselection_probability,
        resolved.admission_name,
        workload.session_admission,
        tuple(workload.session_admission.model_dump(mode="json").items()),
    )


def _resolved_bindings(
    plan: _ResolutionPlan,
    resolution: SchedulingResolution,
) -> tuple[PluginBinding, ...]:
    sources = {
        binding.category: binding
        for binding in resolution.bindings
        if binding.category in _binding_categories(plan)
    }
    missing = set(_binding_categories(plan)).difference(sources)
    if missing:
        raise ValueError(f"Scheduling Resolution is missing private Component(s): {sorted(missing)!r}")
    private = _ordered_bindings(plan, sources, identity_items=plan.identity_items)
    workload = next(
        (binding for binding in resolution.bindings if binding.category == "workload"),
        None,
    )
    if workload is None:
        raise ValueError("Scheduling Resolution is missing the complete Workload binding")
    return (replace(workload, order=0),) + tuple(
        replace(binding, order=index + 1) for index, binding in enumerate(private)
    )


def _ordered_bindings(
    plan: _ResolutionPlan,
    sources: dict[str, PluginBinding],
    *,
    identity_items: tuple[tuple[str, object], ...] | None = None,
) -> tuple[PluginBinding, ...]:
    resolved = []
    for index, category in enumerate(_binding_categories(plan)):
        source = sources[category]
        config = (
            dict(identity_items) if index == 0 and identity_items is not None else source.config
        )
        resolved.append(replace(source, config=config, order=index))
    return tuple(resolved)


def _binding_categories(plan: _ResolutionPlan) -> tuple[str, ...]:
    return (
        "workload-controller",
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
    )


def _policy_components(
    workload: SchedulingWorkload,
    plan: _ResolutionPlan,
    bindings: tuple[PluginBinding, ...],
    *,
    global_seed: int,
    trial_identity: str,
) -> tuple[object, object, object, object, object, object, int, SchedulingRandomness | None]:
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
            _bind_randomness((arrival, admission), global_seed=global_seed, trial_identity=trial_identity),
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


def _binding(bindings: tuple[PluginBinding, ...], category: str) -> PluginBinding:
    return next(binding for binding in bindings if binding.category == category)


def _frozen_policy_config(binding: PluginBinding, configured: BaseModel) -> object:
    if binding.name == configured.kind:
        return type(configured).model_validate(
            dict(binding.config), context={"normalized_duration_ns": True}
        )
    return binding.config


def _build_policy(binding: PluginBinding, config: object, label: str) -> object:
    if not callable(binding.factory):
        raise TypeError(f"{label} has no factory")
    return binding.factory(config)


def _bind_randomness(
    components: tuple[object, ...], *, global_seed: int, trial_identity: str
) -> SchedulingRandomness | None:
    needs_randomness = any(
        (
            isinstance(component, RequestRateArrival) and component.stochastic
        )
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
        elif (
            isinstance(component, ReadySelectionPolicy)
            and (
                component.mode is ReadyDispatch.RANDOM
                or component.session_reselection_probability not in {0.0, 1.0}
            )
        ):
            component.bind_randomness(randomness)
    return randomness


def _duration_ns(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds * 1e9)


def resolve_scheduling_resolution(
    workload: SchedulingWorkload,
    *,
    binding=None,
    plugin_graph: PluginGraph | None = None,
    workload_compilation=None,
) -> SchedulingResolution:
    # Resolve controller-derived identity and workload bindings exactly once.
    if workload_compilation is not None:
        workload = workload_compilation.workload

    if plugin_graph is not None:

        def binding(registry, name, config, order=None):
            # Only the complete Workload binding is public.  These registry
            # bindings are private Components created during Workload assembly.
            return _registry_binding(
                registry,
                name,
                config,
                order=0 if order is None else order,
            )

        workload_binding = plugin_graph.plugin("workload")
    else:
        binding = binding or _registry_binding
        workload_binding = PluginBinding("workload", f"builtin/{workload.kind}", "1")
    controller = binding(CONTROLLERS, workload.kind, workload.model_dump(mode="json"), 0)
    sources = {"workload-controller": controller}
    factory = controller.factory
    if not callable(factory):
        raise TypeError(f"{workload.kind} controller must be callable")
    plan = _resolution_plan(workload, factory(workload))
    arrival_name, arrival_config = (
        ("capacity", {"limit": plan.arrival.limit, "duration_s": plan.duration_s})
        if isinstance(plan.arrival, CapacityArrival)
        else (
            (
                "historical",
                {
                    "time_scale": workload.time_scale,
                    **({"cycle": True} if workload.on_exhaustion.value == "cycle" else {}),
                },
            )
            if isinstance(plan.arrival, HistoricalArrival)
            else (
                plan.arrival.arrival.value,
                {"rate": plan.arrival.request_rate, "burstiness": plan.arrival.burstiness},
            )
        )
    )
    sources["arrival-policy"] = binding(ARRIVAL_POLICIES, arrival_name, arrival_config)
    sources["ready-selection-policy"] = (
        binding(
            READY_SELECTION_POLICIES,
            plan.ready_selection.value,
            {"session_reselection_probability": plan.session_reselection_probability},
        )
        if plan.ready_selection is not None
        else PluginBinding("ready-selection-policy", "not-applicable", "1")
    )
    if plan.session_options is not None:
        sources.update(
            {
                "think-time-policy": binding(
                    THINK_TIME_POLICIES,
                    workload.think_time.kind,
                    workload.think_time.model_dump(mode="json"),
                ),
                "context-policy": binding(
                    CONTEXT_POLICIES,
                    workload.context.kind,
                    workload.context.model_dump(mode="json"),
                ),
                "error-policy": binding(
                    ERROR_POLICIES,
                    workload.error_policy.value,
                    {},
                ),
            }
        )
    else:
        sources.update(
            {
                category: PluginBinding(category, "not-applicable", "1")
                for category in (
                    "think-time-policy",
                    "context-policy",
                    "error-policy",
                )
            }
        )
    if plan.admission_name is not None:
        sources["admission-policy"] = binding(
            ADMISSION_POLICIES,
            plan.admission_name,
            dict(plan.admission_manifest),
        )
    else:
        sources["admission-policy"] = PluginBinding("admission-policy", "not-applicable", "1")
    private_bindings = _ordered_bindings(plan, sources, identity_items=plan.identity_items)
    return SchedulingResolution(
        workload.kind,
        plan,
        (replace(workload_binding, order=0),)
        + tuple(replace(item, order=index + 1) for index, item in enumerate(private_bindings)),
        workload,
        None if workload_compilation is None else workload_compilation.cancel,
        None if workload_compilation is None else workload_compilation.retry,
    )


def _registry_binding(registry, name, config, order=None):
    return registry.binding(name, config=config, **({} if order is None else {"order": order}))
