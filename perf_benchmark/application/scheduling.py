from __future__ import annotations

from dataclasses import replace

from perf_benchmark.application.components import ComponentGraph, freeze_plugin_registries
from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    THINK_TIME_POLICIES,
    IndependentResolutionInput,
    resolve_policy_parts,
)
from perf_benchmark.config import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import ReadyDispatch
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.engine.arrival import RequestRateArrival
from perf_benchmark.engine.trial import (
    BoundedCursorAdapter,
    CapacityArrival,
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
    resolved_mode = _resolve_mode_source(
        workload, first_turn_state, component_graph
    )
    bindings = _resolved_bindings(
        workload,
        resolved_mode,
        component_graph,
        has_warmed_first_turn=first_turn_state is not None,
    )
    _validate_policy_parts(workload, resolved_mode)
    max_in_flight, max_active = _capacity_limits(workload, resolved_mode)
    arrival, admission, ready, think, context, error = _policy_components(
        workload, resolved_mode, bindings
    )
    policy = ResolvedSchedulingPolicy(
        bindings,
        arrival,
        admission,
        ready,
        think,
        context,
        error,
        max_active_sessions=max_active,
        session_options=_session_options(workload, resolved_mode),
        first_turn_state=first_turn_state,
    )
    prefetch_bytes = mb_to_bytes(dataset.prefetch_mb, "dataset.prefetch_mb")
    context = getattr(workload, "context", None)
    context_bytes = getattr(getattr(resolved_mode, "context", None), "max_bytes", 0)
    if context is not None and hasattr(context, "max_mb") and context_bytes <= 0:
        raise TypeError("append-actual-output context policy must expose max_bytes")
    limits = TrialLimits(
        max_in_flight,
        max_active,
        dataset.prefetch_units,
        prefetch_bytes,
        context_bytes,
    )
    duration_s = (
        resolved_mode.duration_s
        if isinstance(resolved_mode, IndependentResolutionInput)
        else getattr(workload, "duration_s", None)
    )
    return TrialInput(
        run_id,
        trial_id,
        BoundedCursorAdapter(cursor, dataset.prefetch_units, prefetch_bytes),
        policy,
        None if duration_s is None else int(duration_s * 1e9),
        int(workload.drain_timeout_s * 1e9),
        limits,
    )


def _resolve_mode_source(
    workload: SchedulingWorkload,
    first_turn_state: object | None,
    component_graph: ComponentGraph,
) -> object:
    resolved = resolve_policy_parts(
        workload,
        first_turn_state,
        component_graph.plugin("workload-controller"),
        component_graph.bindings,
    )
    if not hasattr(workload, "think_time") and not isinstance(
        resolved, IndependentResolutionInput
    ):
        raise TypeError(f"{workload.kind} controller must return IndependentResolutionInput")
    return resolved


def _resolved_bindings(
    workload: SchedulingWorkload,
    resolved_mode: object,
    graph: ComponentGraph,
    *,
    has_warmed_first_turn: bool,
) -> tuple[PluginBinding, ...]:
    categories = ["workload-controller"]
    if not isinstance(resolved_mode, IndependentResolutionInput):
        categories.extend(("think-time-policy", "context-policy", "error-policy"))
    categories.append("admission-policy")
    if isinstance(workload, FixedActiveSessionsConfig):
        categories.pop()
    resolved = []
    for index, category in enumerate(categories):
        source = graph.plugin(category)
        config = (
            _policy_identity_config(workload, resolved_mode, has_warmed_first_turn)
            if index == 0
            else source.config
        )
        resolved.append(replace(source, config=config, order=index))
    return tuple(resolved)


def _capacity_limits(
    workload: SchedulingWorkload, resolved_mode: object
) -> tuple[int, int]:
    if isinstance(resolved_mode, IndependentResolutionInput):
        return resolved_mode.max_in_flight, 0
    if isinstance(workload, FixedActiveSessionsConfig):
        return workload.max_in_flight_requests, workload.active_sessions
    return workload.max_in_flight_requests, workload.max_active_sessions


def _validate_policy_parts(workload: SchedulingWorkload, policy_parts: object) -> None:
    common = {
        FixedActiveSessionsConfig: ("active_sessions", "duration_s"),
        SessionRequestRateConfig: (
            "request_rate",
            "max_in_flight",
            "arrival",
            "burstiness",
            "seed",
            "admission",
            "ready_dispatch",
        ),
    }
    session = (
        "think_time",
        "context",
        "error_policy",
        "skip_first_turn",
        "max_request_turns",
        "first_turn_state",
    )
    if isinstance(policy_parts, IndependentResolutionInput):
        return
    expected = common[type(workload)] + session
    missing = [name for name in expected if not hasattr(policy_parts, name)]
    if missing:
        raise TypeError(
            f"resolved {workload.kind} policy parts are missing: {', '.join(missing)}"
        )


def _policy_components(
    workload: SchedulingWorkload,
    resolved: object,
    bindings: tuple[PluginBinding, ...],
) -> tuple[object, ...]:
    unused = NotApplicablePolicy
    if isinstance(resolved, IndependentResolutionInput):
        return (
            resolved.arrival,
            bindings[1].factory(workload),
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
        )
    if isinstance(workload, FixedActiveSessionsConfig):
        return (
            CapacityArrival(
                resolved.active_sessions, _duration_ns(resolved.duration_s)
            ),
            unused("session-admission"),
            ReadySelectionPolicy(ReadyDispatch.FIFO),
            resolved.think_time,
            resolved.context,
            resolved.error_policy,
        )
    arrival = RequestRateArrival(
        resolved.request_rate,
        resolved.arrival,
        resolved.burstiness,
        resolved.seed,
    )
    return (
        arrival,
        resolved.admission,
        ReadySelectionPolicy(resolved.ready_dispatch, resolved.seed),
        resolved.think_time,
        resolved.context,
        resolved.error_policy,
    )


def _duration_ns(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds * 1e9)


def _session_options(
    workload: SchedulingWorkload, policy_parts: object
) -> SessionExecutionOptions | None:
    if isinstance(policy_parts, IndependentResolutionInput):
        return None
    return SessionExecutionOptions(
        skip_first_turn=policy_parts.skip_first_turn,
        max_request_turns=policy_parts.max_request_turns,
        has_warmed_first_turn=policy_parts.first_turn_state is not None,
    )


def _policy_identity_config(
    workload: SchedulingWorkload,
    resolved_mode: object,
    has_warmed_first_turn: bool,
) -> dict[str, object]:
    if isinstance(resolved_mode, IndependentResolutionInput):
        return dict(resolved_mode.identity_items)
    values = {
        "max_in_flight_requests": workload.max_in_flight_requests,
        "skip_first_turn": workload.skip_first_turn,
        "max_request_turns": workload.max_request_turns,
        "warmup_first_turn": workload.warmup_first_turn,
        "has_warmed_first_turn": has_warmed_first_turn,
    }
    if isinstance(workload, FixedActiveSessionsConfig):
        values.update(active_sessions=workload.active_sessions, duration_s=workload.duration_s)
        return values
    values.update(
        request_rate=workload.request_rate,
        arrival=workload.arrival.value,
        burstiness=workload.burstiness,
        seed=workload.seed,
        max_active_sessions=workload.max_active_sessions,
        ready_dispatch=workload.ready_dispatch.value,
    )
    return values


def workload_plugin_bindings(workload: SchedulingWorkload) -> tuple[PluginBinding, ...]:
    controller = CONTROLLERS.binding(
        workload.kind, config=workload.model_dump(mode="json"), order=0
    )
    bindings = [controller]
    if not hasattr(workload, "think_time"):
        resolved = controller.factory(workload, None, ())
        if not isinstance(resolved, IndependentResolutionInput):
            raise TypeError(f"{workload.kind} controller must return IndependentResolutionInput")
        bindings.append(
            ADMISSION_POLICIES.binding(resolved.admission_name, config={}, order=1)
        )
    else:
        bindings.extend(
            (
                THINK_TIME_POLICIES.binding(
                    workload.think_time.kind,
                    config=workload.think_time.model_dump(mode="json"),
                    order=1,
                ),
                CONTEXT_POLICIES.binding(
                    workload.context.kind,
                    config=workload.context.model_dump(mode="json"),
                    order=2,
                ),
                PluginBinding(
                    category="error-policy",
                    name=getattr(workload.error_policy, "value", str(workload.error_policy)),
                    version="1",
                    config={"max_turn_retries": workload.max_turn_retries},
                    order=3,
                ),
            )
        )
    if isinstance(workload, SessionRequestRateConfig):
        bindings.append(
            ADMISSION_POLICIES.binding(
                workload.session_admission.kind,
                config=workload.session_admission.model_dump(mode="json"),
                order=4,
            )
        )
    return tuple(bindings)
