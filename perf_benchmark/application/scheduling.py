from __future__ import annotations

from dataclasses import replace
from typing import TypeAlias

from perf_benchmark.application.components import ComponentGraph, freeze_plugin_registries
from perf_benchmark.application.controllers import resolve_policy_parts, workload_plugin_bindings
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
    HistoricalArrival,
    NotApplicablePolicy,
    ReadySelectionPolicy,
    ResolvedSchedulingPolicy,
    SessionExecutionOptions,
    TrialInput,
    TrialLimits,
)

SchedulingWorkload: TypeAlias = (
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
    bindings = _resolved_bindings(
        workload,
        component_graph,
        has_warmed_first_turn=first_turn_state is not None,
    )
    policy_parts = _resolve_policy_parts_source(
        workload, first_turn_state, component_graph
    )
    _validate_policy_parts(workload, policy_parts)
    max_in_flight, max_active = _capacity_limits(workload)
    arrival, admission, ready, think, context, error = _policy_parts(workload, policy_parts)
    policy = ResolvedSchedulingPolicy(
        bindings,
        arrival,
        admission,
        ready,
        think,
        context,
        error,
        max_active_sessions=max_active,
        session_options=_session_options(workload, policy_parts),
        first_turn_state=first_turn_state,
    )
    prefetch_bytes = mb_to_bytes(dataset.prefetch_mb, "dataset.prefetch_mb")
    context = getattr(workload, "context", None)
    context_bytes = getattr(getattr(policy_parts, "context", None), "max_bytes", 0)
    if context is not None and hasattr(context, "max_mb") and context_bytes <= 0:
        raise TypeError("append-actual-output context policy must expose max_bytes")
    limits = TrialLimits(
        max_in_flight,
        max_active,
        dataset.prefetch_units,
        prefetch_bytes,
        context_bytes,
    )
    duration_s = getattr(workload, "duration_s", None)
    return TrialInput(
        run_id,
        trial_id,
        BoundedCursorAdapter(cursor, dataset.prefetch_units, prefetch_bytes),
        policy,
        None if duration_s is None else int(duration_s * 1e9),
        int(workload.drain_timeout_s * 1e9),
        limits,
    )


def _resolve_policy_parts_source(
    workload: SchedulingWorkload,
    first_turn_state: object | None,
    component_graph: ComponentGraph,
) -> object:
    if isinstance(workload, HistoricalReplayConfig):
        policy_factory = component_graph.plugin("workload-controller").factory
        if not callable(policy_factory):
            raise TypeError("historical replay scheduling policy has no factory")
        return policy_factory(
            workload, first_turn_state, component_graph.bindings
        )
    return resolve_policy_parts(
        workload,
        first_turn_state,
        component_graph.plugin("workload-controller"),
        component_graph.bindings,
    )


def _resolved_bindings(
    workload: SchedulingWorkload,
    graph: ComponentGraph,
    *,
    has_warmed_first_turn: bool,
) -> tuple[PluginBinding, ...]:
    resolved = []
    for index, desired in enumerate(workload_plugin_bindings(workload)):
        matches = graph.plugins(desired.category)
        source = next((item for item in matches if item.name == desired.name), None)
        source = source or (matches[0] if len(matches) == 1 else desired)
        config = (
            _policy_identity_config(workload, has_warmed_first_turn)
            if index == 0
            else source.config
        )
        resolved.append(replace(source, config=config, order=desired.order))
    return tuple(resolved)


def _capacity_limits(workload: SchedulingWorkload) -> tuple[int, int]:
    if isinstance(workload, FixedConcurrencyConfig):
        return workload.concurrency, 0
    if isinstance(workload, FixedActiveSessionsConfig):
        return workload.max_in_flight_requests, workload.active_sessions
    if isinstance(workload, SessionRequestRateConfig):
        return workload.max_in_flight_requests, workload.max_active_sessions
    return workload.max_in_flight_requests, 0


def _validate_policy_parts(workload: SchedulingWorkload, policy_parts: object) -> None:
    common = {
        FixedConcurrencyConfig: ("concurrency", "duration_s", "admission"),
        RequestRateConfig: (
            "request_rate",
            "max_in_flight",
            "arrival",
            "burstiness",
            "seed",
            "duration_s",
            "admission",
        ),
        HistoricalReplayConfig: ("time_scale", "admission"),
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
    expected = common[type(workload)]
    if isinstance(workload, (FixedActiveSessionsConfig, SessionRequestRateConfig)):
        expected += session
    missing = [name for name in expected if not hasattr(policy_parts, name)]
    if missing:
        raise TypeError(
            f"resolved {workload.kind} policy parts are missing: {', '.join(missing)}"
        )


def _policy_parts(workload: SchedulingWorkload, policy_parts: object) -> tuple[object, ...]:
    unused = NotApplicablePolicy
    if isinstance(workload, FixedConcurrencyConfig):
        return (
            CapacityArrival(policy_parts.concurrency, _duration_ns(policy_parts.duration_s)),
            policy_parts.admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
        )
    if isinstance(workload, RequestRateConfig):
        return (
            RequestRateArrival(
                policy_parts.request_rate,
                policy_parts.arrival,
                policy_parts.burstiness,
                policy_parts.seed,
            ),
            policy_parts.admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
        )
    if isinstance(workload, HistoricalReplayConfig):
        return (
            HistoricalArrival(policy_parts.time_scale),
            policy_parts.admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
        )
    if isinstance(workload, FixedActiveSessionsConfig):
        return (
            CapacityArrival(
                policy_parts.active_sessions, _duration_ns(policy_parts.duration_s)
            ),
            unused("session-admission"),
            ReadySelectionPolicy(ReadyDispatch.FIFO),
            policy_parts.think_time,
            policy_parts.context,
            policy_parts.error_policy,
        )
    arrival = RequestRateArrival(
        policy_parts.request_rate,
        policy_parts.arrival,
        policy_parts.burstiness,
        policy_parts.seed,
    )
    return (
        arrival,
        policy_parts.admission,
        ReadySelectionPolicy(policy_parts.ready_dispatch, policy_parts.seed),
        policy_parts.think_time,
        policy_parts.context,
        policy_parts.error_policy,
    )


def _duration_ns(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds * 1e9)


def _session_options(
    workload: SchedulingWorkload, policy_parts: object
) -> SessionExecutionOptions | None:
    if not isinstance(workload, (FixedActiveSessionsConfig, SessionRequestRateConfig)):
        return None
    return SessionExecutionOptions(
        skip_first_turn=policy_parts.skip_first_turn,
        max_request_turns=policy_parts.max_request_turns,
        has_warmed_first_turn=policy_parts.first_turn_state is not None,
    )


def _policy_identity_config(
    workload: SchedulingWorkload, has_warmed_first_turn: bool
) -> dict[str, object]:
    if isinstance(workload, FixedConcurrencyConfig):
        return {"concurrency": workload.concurrency, "duration_s": workload.duration_s}
    if isinstance(workload, RequestRateConfig):
        return {
            "request_rate": workload.request_rate,
            "arrival": workload.arrival.value,
            "burstiness": workload.burstiness,
            "seed": workload.seed,
            "max_in_flight_requests": workload.max_in_flight_requests,
            "duration_s": workload.duration_s,
        }
    if isinstance(workload, HistoricalReplayConfig):
        return {
            "time_scale": workload.time_scale,
            "max_in_flight_requests": workload.max_in_flight_requests,
        }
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
