from __future__ import annotations

from dataclasses import replace
from typing import TypeAlias

from perf_benchmark.application.components import ComponentGraph, freeze_plugin_registries
from perf_benchmark.application.controllers import build_controller, workload_plugin_bindings
from perf_benchmark.config import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import ReadyDispatch
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.engine.arrival import RequestRateArrival, RequestRateController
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
    controller = _resolve_policy_parts_source(
        workload, first_turn_state, component_graph
    )
    _validate_controller(workload, controller)
    max_in_flight, max_active = _capacity_limits(workload)
    arrival, admission, ready, think, context, error = _policy_parts(workload, controller)
    policy = ResolvedSchedulingPolicy(
        bindings,
        arrival,
        admission,
        ready,
        think,
        context,
        error,
        max_active_sessions=max_active,
        session_options=_session_options(workload, controller),
        first_turn_state=first_turn_state,
    )
    context_bytes = getattr(getattr(workload, "context", None), "max_bytes", 0)
    limits = TrialLimits(
        max_in_flight,
        max_active,
        dataset.prefetch_units,
        dataset.prefetch_bytes,
        context_bytes,
    )
    duration_s = getattr(workload, "duration_s", None)
    return TrialInput(
        run_id,
        trial_id,
        BoundedCursorAdapter(cursor, dataset.prefetch_units, dataset.prefetch_bytes),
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
        controller_factory = component_graph.plugin("workload-controller").factory
        if not callable(controller_factory):
            raise TypeError("historical replay workload controller has no factory")
        return controller_factory(
            workload, first_turn_state, component_graph.bindings
        )
    return build_controller(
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
            _controller_identity_config(workload, has_warmed_first_turn)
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


def _validate_controller(workload: SchedulingWorkload, controller: object) -> None:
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
    missing = [name for name in expected if not hasattr(controller, name)]
    if missing:
        raise TypeError(
            f"resolved {workload.kind} controller is missing: {', '.join(missing)}"
        )


def _policy_parts(workload: SchedulingWorkload, controller: object) -> tuple[object, ...]:
    unused = NotApplicablePolicy
    if isinstance(workload, FixedConcurrencyConfig):
        return (
            CapacityArrival(controller.concurrency, _duration_ns(controller.duration_s)),
            controller.admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
        )
    if isinstance(workload, RequestRateConfig):
        return (
            RequestRateArrival(
                controller.request_rate,
                controller.arrival,
                controller.burstiness,
                controller.seed,
            ),
            controller.admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
        )
    if isinstance(workload, HistoricalReplayConfig):
        return (
            HistoricalArrival(controller.time_scale),
            controller.admission,
            unused("ready-selection"),
            unused("think-time"),
            unused("context"),
            unused("error"),
        )
    if isinstance(workload, FixedActiveSessionsConfig):
        return (
            CapacityArrival(controller.active_sessions, _duration_ns(controller.duration_s)),
            unused("session-admission"),
            ReadySelectionPolicy(ReadyDispatch.FIFO),
            controller.think_time,
            controller.context,
            controller.error_policy,
        )
    arrival = RequestRateController(
        controller.request_rate,
        controller.max_in_flight,
        controller.arrival,
        controller.burstiness,
        controller.seed,
    )
    return (
        arrival,
        controller.admission,
        ReadySelectionPolicy(controller.ready_dispatch, controller.seed),
        controller.think_time,
        controller.context,
        controller.error_policy,
    )


def _duration_ns(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds * 1e9)


def _session_options(
    workload: SchedulingWorkload, controller: object
) -> SessionExecutionOptions | None:
    if not isinstance(workload, (FixedActiveSessionsConfig, SessionRequestRateConfig)):
        return None
    return SessionExecutionOptions(
        skip_first_turn=controller.skip_first_turn,
        max_request_turns=controller.max_request_turns,
        has_warmed_first_turn=controller.first_turn_state is not None,
    )


def _controller_identity_config(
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
