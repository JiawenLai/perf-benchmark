from __future__ import annotations

from typing import NamedTuple

from perf_benchmark.config import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.models import ArrivalKind, ReadyDispatch, SessionErrorAction
from perf_benchmark.core.plugins import PluginRegistry

from perf_benchmark.engine.admission import AlwaysAdmit
from perf_benchmark.engine.arrival import RequestRateArrival
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    ArrivalGapApproximationThinkTime,
    DistributionThinkTime,
    FixedSessionArrivalRateAdmission,
    FixedThinkTime,
    HistoricalSessionArrivalAdmission,
    RecordedCompletionGapThinkTime,
    RecordedContextPolicy,
    SessionErrorPolicy,
    WeightedReadyVsNewAdmission,
    ZeroThinkTime,
)
from perf_benchmark.engine.trial import CapacityArrival, HistoricalArrival, ReadySelectionPolicy

ARRIVAL_POLICIES = PluginRegistry("arrival-policy")
THINK_TIME_POLICIES = PluginRegistry("think-time-policy")
CONTEXT_POLICIES = PluginRegistry("context-policy")
ADMISSION_POLICIES = PluginRegistry("admission-policy")
READY_SELECTION_POLICIES = PluginRegistry("ready-selection-policy")
ERROR_POLICIES = PluginRegistry("error-policy")
CONTROLLERS = PluginRegistry("workload-controller")


IndependentResolutionInput = NamedTuple(
    "IndependentResolutionInput",
    [("admission_name", str), ("arrival", CapacityArrival | RequestRateArrival | HistoricalArrival),
     ("max_in_flight", int), ("duration_s", float | None),
     ("identity_items", tuple[tuple[str, object], ...])],
)


class FixedConcurrencyModeAdapter:
    unit_kind = "independent"

    def __call__(self, value: FixedConcurrencyConfig) -> IndependentResolutionInput:
        return IndependentResolutionInput(
            "always-admit",
            CapacityArrival(
                value.concurrency,
                None if value.duration_s is None else int(value.duration_s * 1e9),
            ),
            value.concurrency,
            value.duration_s,
            (("concurrency", value.concurrency), ("duration_s", value.duration_s)),
        )


class RequestRateModeAdapter:
    unit_kind = "independent"

    def __call__(self, value: RequestRateConfig) -> IndependentResolutionInput:
        return IndependentResolutionInput(
            "always-admit",
            RequestRateArrival(
                value.request_rate, value.arrival, value.burstiness, value.seed
            ),
            value.max_in_flight_requests,
            value.duration_s,
            (
                ("request_rate", value.request_rate),
                ("arrival", value.arrival.value),
                ("burstiness", value.burstiness),
                ("seed", value.seed),
                ("max_in_flight_requests", value.max_in_flight_requests),
                ("duration_s", value.duration_s),
            ),
        )


class HistoricalReplayModeAdapter:
    unit_kind = "independent"

    def __call__(self, value: HistoricalReplayConfig) -> IndependentResolutionInput:
        return IndependentResolutionInput(
            "always-admit",
            HistoricalArrival(value.time_scale),
            value.max_in_flight_requests,
            None,
            (
                ("time_scale", value.time_scale),
                ("max_in_flight_requests", value.max_in_flight_requests),
            ),
        )


FixedActiveSessionsResolutionInput = NamedTuple(
    "FixedActiveSessionsResolutionInput",
    [("active_sessions", int), ("max_in_flight", int), ("skip_first_turn", bool),
     ("max_request_turns", int | None), ("duration_s", float | None)],
)
SessionRequestRateResolutionInput = NamedTuple(
    "SessionRequestRateResolutionInput",
    [("request_rate", float), ("arrival", ArrivalKind), ("max_active_sessions", int),
     ("max_in_flight", int), ("admission_name", str), ("ready_dispatch", ReadyDispatch),
     ("burstiness", float), ("seed", int), ("skip_first_turn", bool),
     ("max_request_turns", int | None)],
)


class FixedActiveSessionsModeAdapter:
    unit_kind = "conversation"

    def __call__(
        self, value: FixedActiveSessionsConfig
    ) -> FixedActiveSessionsResolutionInput:
        return FixedActiveSessionsResolutionInput(
            value.active_sessions,
            value.max_in_flight_requests,
            value.skip_first_turn,
            value.max_request_turns,
            value.duration_s,
        )


class SessionRequestRateModeAdapter:
    unit_kind = "conversation"

    def __call__(
        self, value: SessionRequestRateConfig
    ) -> SessionRequestRateResolutionInput:
        return SessionRequestRateResolutionInput(
            value.request_rate,
            value.arrival,
            value.max_active_sessions,
            value.max_in_flight_requests,
            value.session_admission.kind,
            value.ready_dispatch,
            value.burstiness,
            value.seed,
            value.skip_first_turn,
            value.max_request_turns,
        )


ARRIVAL_POLICIES.register(
    "capacity",
    lambda value: CapacityArrival(
        value["limit"],
        None
        if value.get("duration_s") is None
        else int(value["duration_s"] * 1_000_000_000),
    ),
)
for _arrival_kind in ArrivalKind:
    ARRIVAL_POLICIES.register(
        _arrival_kind.value,
        lambda value, kind=_arrival_kind: RequestRateArrival(
            value["rate"], kind, value["burstiness"], value["seed"]
        ),
    )
ARRIVAL_POLICIES.register(
    "historical", lambda value: HistoricalArrival(value["time_scale"])
)

THINK_TIME_POLICIES.register("zero", lambda _value: ZeroThinkTime())
THINK_TIME_POLICIES.register("fixed", lambda value: FixedThinkTime(value.seconds))
THINK_TIME_POLICIES.register(
    "distribution",
    lambda value: DistributionThinkTime(
        value.distribution,
        value.mean_seconds,
        value.stddev_seconds,
        value.minimum_seconds,
        value.maximum_seconds,
        value.seed,
    ),
)
THINK_TIME_POLICIES.register(
    "recorded-completion-gap", lambda _value: RecordedCompletionGapThinkTime()
)
THINK_TIME_POLICIES.register(
    "arrival-gap-approximation", lambda _value: ArrivalGapApproximationThinkTime()
)
CONTEXT_POLICIES.register(
    "append-actual-output",
    lambda value: AppendActualOutputPolicy(mb_to_bytes(value.max_mb, "context.max_mb")),
)
CONTEXT_POLICIES.register("recorded", lambda _value: RecordedContextPolicy())
ADMISSION_POLICIES.register(
    "always-admit",
    lambda _value: AlwaysAdmit(),
)
ADMISSION_POLICIES.register(
    "weighted-ready-vs-new",
    lambda value: WeightedReadyVsNewAdmission(
        value.ready_weight, value.new_session_weight, value.seed
    ),
)
ADMISSION_POLICIES.register(
    "fixed-session-arrival-rate",
    lambda value: FixedSessionArrivalRateAdmission(
        value.session_rate, value.arrival, value.burstiness, value.seed
    ),
)
ADMISSION_POLICIES.register(
    "historical-session-arrival",
    lambda value: HistoricalSessionArrivalAdmission(value.time_scale),
)

for _ready_dispatch in ReadyDispatch:
    READY_SELECTION_POLICIES.register(
        _ready_dispatch.value,
        lambda value, mode=_ready_dispatch: ReadySelectionPolicy(
            mode, value.get("seed", 0)
        ),
    )

for _error_action in SessionErrorAction:
    ERROR_POLICIES.register(
        _error_action.value,
        lambda value, action=_error_action: SessionErrorPolicy(
            action, value["max_turn_retries"]
        ),
    )


CONTROLLERS.register(
    "fixed-concurrency",
    FixedConcurrencyModeAdapter(),
)
CONTROLLERS.register(
    "request-rate",
    RequestRateModeAdapter(),
)
CONTROLLERS.register(
    "historical-replay",
    HistoricalReplayModeAdapter(),
)
CONTROLLERS.register(
    "fixed-active-sessions",
    FixedActiveSessionsModeAdapter(),
)
CONTROLLERS.register(
    "session-request-rate",
    SessionRequestRateModeAdapter(),
)
