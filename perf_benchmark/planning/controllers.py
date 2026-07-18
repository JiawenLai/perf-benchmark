from __future__ import annotations

from perf_benchmark.config.models import (
    AppendActualOutputContextConfig,
    ArrivalGapApproximationThinkTimeConfig,
    DistributionThinkTimeConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FixedThinkTimeConfig,
    HistoricalReplayConfig,
    LegacyClientLanesConfig,
    RecordedCompletionGapThinkTimeConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.engine.arrival import HistoricalReplayController, RequestRateController
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.legacy_lanes import LegacyClientLanesController
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    ArrivalGapApproximationThinkTime,
    DistributionThinkTime,
    FixedActiveSessionsController,
    FixedSessionArrivalRateAdmission,
    FixedThinkTime,
    HistoricalSessionArrivalAdmission,
    RecordedCompletionGapThinkTime,
    RecordedContextPolicy,
    SessionRequestRateController,
    WeightedReadyVsNewAdmission,
    ZeroThinkTime,
)


def build_controller(workload, first_turn_state=None):
    if isinstance(workload, FixedConcurrencyConfig):
        return FixedConcurrencyController(workload.concurrency, workload.duration_s)
    if isinstance(workload, RequestRateConfig):
        return RequestRateController(
            request_rate=workload.request_rate,
            max_in_flight=workload.max_in_flight_requests,
            arrival=workload.arrival,
            burstiness=workload.burstiness,
            seed=workload.seed,
            duration_s=workload.duration_s,
        )
    if isinstance(workload, HistoricalReplayConfig):
        return HistoricalReplayController(
            workload.time_scale, workload.max_in_flight_requests
        )
    if isinstance(workload, FixedActiveSessionsConfig):
        think_time, context = _session_policies(workload)
        return FixedActiveSessionsController(
            active_sessions=workload.active_sessions,
            max_in_flight=workload.max_in_flight_requests,
            think_time=think_time,
            context=context,
            skip_first_turn=workload.skip_first_turn,
            max_request_turns=workload.max_request_turns,
            first_turn_state=first_turn_state,
            duration_s=workload.duration_s,
        )
    if isinstance(workload, SessionRequestRateConfig):
        think_time, context = _session_policies(workload)
        return SessionRequestRateController(
            request_rate=workload.request_rate,
            arrival=workload.arrival,
            burstiness=workload.burstiness,
            seed=workload.seed,
            max_active_sessions=workload.max_active_sessions,
            max_in_flight=workload.max_in_flight_requests,
            think_time=think_time,
            context=context,
            admission=_admission_policy(workload.session_admission),
            ready_dispatch=workload.ready_dispatch,
            skip_first_turn=workload.skip_first_turn,
            max_request_turns=workload.max_request_turns,
            first_turn_state=first_turn_state,
        )
    if isinstance(workload, LegacyClientLanesConfig):
        return LegacyClientLanesController(
            workload.clients,
            workload.per_client_request_rate,
            workload.max_active_sessions_per_client,
            workload.conversation_sampling,
            workload.seed,
            _context_policy(workload.context),
            workload.skip_first_turn,
            workload.max_request_turns,
        )
    raise TypeError(f"unsupported workload config: {type(workload)!r}")


def max_in_flight(workload) -> int:
    if isinstance(workload, FixedConcurrencyConfig):
        return workload.concurrency
    if isinstance(workload, LegacyClientLanesConfig):
        return workload.clients
    return workload.max_in_flight_requests


def _session_policies(workload):
    config = workload.think_time
    if isinstance(config, FixedThinkTimeConfig):
        think_time = FixedThinkTime(config.seconds)
    elif isinstance(config, DistributionThinkTimeConfig):
        think_time = DistributionThinkTime(
            config.distribution, config.mean_seconds, config.stddev_seconds,
            config.minimum_seconds, config.maximum_seconds, config.seed,
        )
    elif isinstance(config, RecordedCompletionGapThinkTimeConfig):
        think_time = RecordedCompletionGapThinkTime()
    elif isinstance(config, ArrivalGapApproximationThinkTimeConfig):
        think_time = ArrivalGapApproximationThinkTime()
    else:
        think_time = ZeroThinkTime()
    return think_time, _context_policy(workload.context)


def _context_policy(context):
    return (
        AppendActualOutputPolicy()
        if isinstance(context, AppendActualOutputContextConfig)
        else RecordedContextPolicy()
    )


def _admission_policy(config):
    if config.kind == "weighted-ready-vs-new":
        return WeightedReadyVsNewAdmission(
            config.ready_weight, config.new_session_weight, config.seed
        )
    if config.kind == "fixed-session-arrival-rate":
        return FixedSessionArrivalRateAdmission(
            config.session_rate, config.arrival, config.burstiness, config.seed
        )
    return HistoricalSessionArrivalAdmission(config.time_scale)
