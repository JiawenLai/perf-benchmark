from __future__ import annotations

from dataclasses import dataclass, replace

from pydantic import BaseModel

from perf_benchmark.application.components import ComponentGraph, freeze_plugin_registries
from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    THINK_TIME_POLICIES,
    FixedActiveSessionsResolutionInput,
    IndependentResolutionInput,
    SessionRequestRateResolutionInput,
)
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import ReadyDispatch, SessionErrorAction
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.datasets.pipeline.feed import WorkloadFeed
from perf_benchmark.engine.arrival import RequestRateArrival
from perf_benchmark.engine.session import AppendActualOutputPolicy, SessionErrorPolicy
from perf_benchmark.engine.trial import (
    BoundedCursorAdapter,
    CapacityArrival,
    HistoricalArrival,
    NotApplicablePolicy,
    ReadySelectionPolicy,
    ResolvedSchedulingPolicy,
    SessionExecutionOptions,
    TrialInput,
    TrialLimits,
)

SchedulingWorkload = (
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig
)
@dataclass(frozen=True, slots=True)
class _ResolutionPlan:
    arrival: CapacityArrival | RequestRateArrival | HistoricalArrival
    max_in_flight: int
    max_active_sessions: int
    duration_s: float | None
    identity_items: tuple[tuple[str, object], ...]
    session_options: SessionExecutionOptions | None
    ready_dispatch: ReadyDispatch | None
    ready_seed: int
    admission_name: str | None
    admission_config: BaseModel | None
    admission_manifest: tuple[tuple[str, object], ...]


def resolve_trial_input(
    run_id: str,
    trial_id: str,
    cursor: object,
    dataset: DatasetConfig,
    workload: SchedulingWorkload,
    component_graph: ComponentGraph,
    first_turn_state: object | None = None,
) -> TrialInput:
    freeze_plugin_registries()
    factory = component_graph.plugin("workload-controller").factory
    if not callable(factory):
        raise TypeError(f"{workload.kind} controller must be callable")
    plan = _resolution_plan(
        workload,
        factory(workload),
        has_warmed_first_turn=first_turn_state is not None,
    )
    bindings = _resolved_bindings(
        plan,
        component_graph,
    )
    admission, ready, think, context, error, context_bytes = _policy_components(
        workload, plan, bindings
    )
    policy = ResolvedSchedulingPolicy(
        bindings,
        plan.arrival,
        admission,
        ready,
        think,
        context,
        error,
        max_active_sessions=plan.max_active_sessions,
        session_options=plan.session_options,
        first_turn_state=first_turn_state,
    )
    prefetch_units, prefetch_bytes = (
        (cursor.plan.max_units, cursor.plan.max_bytes)
        if isinstance(cursor, WorkloadFeed)
        else (
            dataset.prefetch_units,
            mb_to_bytes(dataset.prefetch_mb, "dataset.prefetch_mb"),
        )
    )
    limits = TrialLimits(
        plan.max_in_flight,
        plan.max_active_sessions,
        prefetch_units,
        prefetch_bytes,
        context_bytes,
    )
    return TrialInput(
        run_id,
        trial_id,
        (
            cursor
            if isinstance(cursor, WorkloadFeed)
            else BoundedCursorAdapter(cursor, prefetch_units, prefetch_bytes)
        ),
        policy,
        None if plan.duration_s is None else int(plan.duration_s * 1e9),
        int(workload.drain_timeout_s * 1e9),
        limits,
    )

def _resolution_plan(
    workload: SchedulingWorkload,
    resolved: object,
    *,
    has_warmed_first_turn: bool,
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
            0,
            resolved.admission_name,
            workload,
            (),
        )
    identity = (
        ("max_in_flight_requests", resolved.max_in_flight),
        ("skip_first_turn", resolved.skip_first_turn),
        ("max_request_turns", resolved.max_request_turns),
        ("warmup_first_turn", resolved.warmup_first_turn),
        ("has_warmed_first_turn", has_warmed_first_turn),
    )
    options = SessionExecutionOptions(
        resolved.skip_first_turn,
        resolved.max_request_turns,
        has_warmed_first_turn,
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
                ("duration_s", resolved.duration_s),
            ),
            options,
            ReadyDispatch.FIFO,
            0,
            None,
            None,
            (),
        )
    return _ResolutionPlan(
        RequestRateArrival(
            resolved.request_rate, resolved.arrival, resolved.burstiness, resolved.seed
        ),
        resolved.max_in_flight,
        resolved.max_active_sessions,
        None,
        identity
        + (
            ("request_rate", resolved.request_rate),
            ("arrival", resolved.arrival.value),
            ("burstiness", resolved.burstiness),
            ("seed", resolved.seed),
            ("max_active_sessions", resolved.max_active_sessions),
            ("ready_dispatch", resolved.ready_dispatch.value),
        ),
        options,
        resolved.ready_dispatch,
        resolved.seed,
        resolved.admission_name,
        workload.session_admission,
        tuple(workload.session_admission.model_dump(mode="json").items()),
    )


def _resolved_bindings(
    plan: _ResolutionPlan,
    graph: ComponentGraph,
) -> tuple[PluginBinding, ...]:
    sources = {category: graph.plugin(category) for category in _binding_categories(plan)}
    return _ordered_bindings(plan, sources, identity_items=plan.identity_items)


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
    session = (
        ("think-time-policy", "context-policy", "error-policy")
        if plan.session_options is not None
        else ()
    )
    admission = ("admission-policy",) if plan.admission_name is not None else ()
    return ("workload-controller", *session, *admission)


def _policy_components(
    workload: SchedulingWorkload,
    plan: _ResolutionPlan,
    bindings: tuple[PluginBinding, ...],
) -> tuple[object, object, object, object, object, int]:
    unused = NotApplicablePolicy
    admission_binding = (
        _binding(bindings, "admission-policy")
        if plan.admission_name is not None
        else None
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
            admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
            0,
        )
    think_binding = _binding(bindings, "think-time-policy")
    context_binding = _binding(bindings, "context-policy")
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
    error_binding = _binding(bindings, "error-policy")
    retries = error_binding.config.get("max_turn_retries")
    if not isinstance(retries, int) or retries < 0:
        raise TypeError("error policy max_turn_retries must be a non-negative integer")
    return (
        admission,
        ReadySelectionPolicy(plan.ready_dispatch, plan.ready_seed),
        think,
        context,
        SessionErrorPolicy(SessionErrorAction(error_binding.name), retries),
        context_bytes,
    )


def _binding(bindings: tuple[PluginBinding, ...], category: str) -> PluginBinding:
    return next(binding for binding in bindings if binding.category == category)


def _frozen_policy_config(binding: PluginBinding, configured: BaseModel) -> object:
    if binding.name == configured.kind:
        return type(configured).model_validate(dict(binding.config))
    return binding.config


def _build_policy(binding: PluginBinding, config: object, label: str) -> object:
    if not callable(binding.factory):
        raise TypeError(f"{label} has no factory")
    return binding.factory(config)


def _duration_ns(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds * 1e9)


def workload_plugin_bindings(workload: SchedulingWorkload) -> tuple[PluginBinding, ...]:
    controller = CONTROLLERS.binding(
        workload.kind, config=workload.model_dump(mode="json"), order=0
    )
    sources = {"workload-controller": controller}
    factory = controller.factory
    if not callable(factory):
        raise TypeError(f"{workload.kind} controller must be callable")
    plan = _resolution_plan(workload, factory(workload), has_warmed_first_turn=False)
    if plan.session_options is not None:
        sources.update(
            {
                "think-time-policy": THINK_TIME_POLICIES.binding(
                    workload.think_time.kind,
                    config=workload.think_time.model_dump(mode="json"),
                ),
                "context-policy": CONTEXT_POLICIES.binding(
                    workload.context.kind,
                    config=workload.context.model_dump(mode="json"),
                ),
                "error-policy": PluginBinding(
                    "error-policy",
                    workload.error_policy.value,
                    "1",
                    config={"max_turn_retries": workload.max_turn_retries},
                ),
            }
        )
    if plan.admission_name is not None:
        sources["admission-policy"] = ADMISSION_POLICIES.binding(
            plan.admission_name,
            config=dict(plan.admission_manifest),
        )
    return _ordered_bindings(plan, sources)
