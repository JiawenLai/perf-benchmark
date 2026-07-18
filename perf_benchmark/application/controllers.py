from __future__ import annotations
from types import MappingProxyType

from perf_benchmark.config.models import (
    AppendActualOutputContextConfig, ArrivalGapApproximationThinkTimeConfig,
    DistributionThinkTimeConfig, FixedActiveSessionsConfig, FixedConcurrencyConfig,
    FixedThinkTimeConfig, HistoricalReplayConfig, LegacyClientLanesConfig,
    RecordedCompletionGapThinkTimeConfig, RecordedContextConfig,
    RequestRateConfig, SessionRequestRateConfig,
)
from perf_benchmark.engine.arrival import HistoricalReplayController, RequestRateController
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.legacy_lanes import LegacyClientLanesController
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy, ArrivalGapApproximationThinkTime,
    DistributionThinkTime, FixedActiveSessionsController,
    FixedSessionArrivalRateAdmission, FixedThinkTime,
    HistoricalSessionArrivalAdmission, RecordedCompletionGapThinkTime,
    RecordedContextPolicy, SessionRequestRateController,
    WeightedReadyVsNewAdmission, ZeroThinkTime,
)

_THINK_TIME = MappingProxyType({
    FixedThinkTimeConfig: lambda value: FixedThinkTime(value.seconds),
    DistributionThinkTimeConfig: lambda value: DistributionThinkTime(
        value.distribution, value.mean_seconds, value.stddev_seconds,
        value.minimum_seconds, value.maximum_seconds, value.seed,
    ),
    RecordedCompletionGapThinkTimeConfig: lambda _value: RecordedCompletionGapThinkTime(),
    ArrivalGapApproximationThinkTimeConfig: lambda _value: ArrivalGapApproximationThinkTime(),
})
_CONTEXT = MappingProxyType({
    AppendActualOutputContextConfig: AppendActualOutputPolicy,
    RecordedContextConfig: RecordedContextPolicy,
})
_ADMISSION = MappingProxyType({
    "weighted-ready-vs-new": lambda value: WeightedReadyVsNewAdmission(
        value.ready_weight, value.new_session_weight, value.seed
    ),
    "fixed-session-arrival-rate": lambda value: FixedSessionArrivalRateAdmission(
        value.session_rate, value.arrival, value.burstiness, value.seed
    ),
    "historical-session-arrival": lambda value: HistoricalSessionArrivalAdmission(value.time_scale),
})

def _session_policies(workload):
    build_think_time = _THINK_TIME.get(type(workload.think_time), lambda _value: ZeroThinkTime())
    return build_think_time(workload.think_time), _CONTEXT[type(workload.context)]()

def _fixed(value, _state):
    return FixedConcurrencyController(value.concurrency, value.duration_s)

def _rate(value, _state):
    return RequestRateController(
        value.request_rate, value.max_in_flight_requests, value.arrival,
        value.burstiness, value.seed, value.duration_s,
    )

def _replay(value, _state):
    return HistoricalReplayController(value.time_scale, value.max_in_flight_requests)

def _active_sessions(value, state):
    think_time, context = _session_policies(value)
    return FixedActiveSessionsController(
        value.active_sessions, value.max_in_flight_requests, think_time, context,
        value.skip_first_turn, value.max_request_turns, state, value.duration_s,
    )

def _session_rate(value, state):
    think_time, context = _session_policies(value)
    return SessionRequestRateController(
        value.request_rate, value.arrival, value.max_active_sessions,
        value.max_in_flight_requests, think_time,
        context, _ADMISSION[value.session_admission.kind](value.session_admission),
        value.ready_dispatch, value.burstiness, value.seed, value.skip_first_turn,
        value.max_request_turns, state,
    )

def _legacy(value, _state):
    return LegacyClientLanesController(
        value.clients, value.per_client_request_rate,
        value.max_active_sessions_per_client, value.conversation_sampling,
        value.seed, _CONTEXT[type(value.context)](), value.skip_first_turn,
        value.max_request_turns,
    )

_CONTROLLERS = MappingProxyType({
    FixedConcurrencyConfig: _fixed,
    RequestRateConfig: _rate,
    HistoricalReplayConfig: _replay,
    FixedActiveSessionsConfig: _active_sessions,
    SessionRequestRateConfig: _session_rate,
    LegacyClientLanesConfig: _legacy,
})

def build_controller(workload, first_turn_state=None):
    try:
        return _CONTROLLERS[type(workload)](workload, first_turn_state)
    except KeyError as error:
        raise TypeError(f"unsupported workload config: {type(workload)!r}") from error

def max_in_flight(workload) -> int:
    name = next(item for item in ("max_in_flight_requests", "concurrency", "clients") if hasattr(workload, item))
    return getattr(workload, name)
