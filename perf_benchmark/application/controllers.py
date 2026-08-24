from __future__ import annotations

from typing import NamedTuple

from perf_benchmark.scheduling.models import (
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

# These registries are implementation details of the built-in Workload
# Components.  They are deliberately not Contract Slots in the run graph.
COMPONENT_REGISTRIES = (
    ARRIVAL_POLICIES,
    THINK_TIME_POLICIES,
    CONTEXT_POLICIES,
    ADMISSION_POLICIES,
    READY_SELECTION_POLICIES,
    ERROR_POLICIES,
    CONTROLLERS,
)


def controller(name: str, *, unit_kind: str):
    def decorate(factory):
        setattr(factory, "unit_kind", unit_kind)
        return CONTROLLERS.register(name, factory)

    return decorate


IndependentResolutionInput = NamedTuple(
    "IndependentResolutionInput",
    [("admission_name", str), ("arrival", CapacityArrival | RequestRateArrival | HistoricalArrival),
     ("max_in_flight", int), ("duration_s", float | None),
     ("identity_items", tuple[tuple[str, object], ...])],
)


FixedActiveSessionsResolutionInput = NamedTuple(
    "FixedActiveSessionsResolutionInput",
    [("active_sessions", int), ("max_in_flight", int), ("skip_first_turn", bool),
     ("max_request_turns", int | None), ("ready_selection", ReadyDispatch),
     ("session_reselection_probability", float), ("duration_s", float | None)],
)
SessionRequestRateResolutionInput = NamedTuple(
    "SessionRequestRateResolutionInput",
    [("request_rate", float), ("arrival", ArrivalKind), ("max_active_sessions", int),
     ("max_in_flight", int), ("admission_name", str), ("ready_selection", ReadyDispatch),
     ("session_reselection_probability", float), ("burstiness", float), ("skip_first_turn", bool),
     ("max_request_turns", int | None), ("duration_s", float | None)],
)


@controller("fixed-concurrency", unit_kind="independent")
def resolve_fixed_concurrency(value: FixedConcurrencyConfig) -> IndependentResolutionInput:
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


@controller("request-rate", unit_kind="independent")
def resolve_request_rate(value: RequestRateConfig) -> IndependentResolutionInput:
    return IndependentResolutionInput(
            "always-admit",
            RequestRateArrival(value.request_rate, value.arrival, value.burstiness),
            value.max_in_flight_requests,
            value.duration_s,
            (
                ("request_rate", value.request_rate),
                ("arrival", value.arrival.value),
                ("burstiness", value.burstiness),
                ("max_in_flight_requests", value.max_in_flight_requests),
                ("duration_s", value.duration_s),
            ),
    )


@controller("historical-replay", unit_kind="independent")
def resolve_historical_replay(value: HistoricalReplayConfig) -> IndependentResolutionInput:
    identity_items = (
        ("time_scale", value.time_scale),
        ("max_in_flight_requests", value.max_in_flight_requests),
    )
    if value.duration_s is not None:
        identity_items += (("duration_s", value.duration_s),)
    return IndependentResolutionInput(
            "always-admit",
            HistoricalArrival(value.time_scale),
            value.max_in_flight_requests,
            value.duration_s,
            identity_items,
    )


@controller("fixed-active-sessions", unit_kind="conversation")
def resolve_fixed_active_sessions(
    value: FixedActiveSessionsConfig,
) -> FixedActiveSessionsResolutionInput:
    return FixedActiveSessionsResolutionInput(
            value.active_sessions,
            value.max_in_flight_requests,
            value.skip_first_turn,
            value.max_request_turns,
            value.ready_selection,
            value.session_reselection_probability,
            value.duration_s,
    )


@controller("session-request-rate", unit_kind="conversation")
def resolve_session_request_rate(
    value: SessionRequestRateConfig,
) -> SessionRequestRateResolutionInput:
    return SessionRequestRateResolutionInput(
            value.request_rate,
            value.arrival,
            value.max_active_sessions,
            value.max_in_flight_requests,
            value.session_admission.kind,
            value.ready_selection,
            value.session_reselection_probability,
            value.burstiness,
            value.skip_first_turn,
            value.max_request_turns,
            value.duration_s,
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
            value["rate"], kind, value["burstiness"]
        ),
    )
ARRIVAL_POLICIES.register(
    "historical",
    lambda value: HistoricalArrival(value["time_scale"], bool(value.get("cycle", False))),
)

THINK_TIME_POLICIES.register("zero", lambda _value: ZeroThinkTime())
THINK_TIME_POLICIES.register("fixed", lambda value: FixedThinkTime(value.seconds))
THINK_TIME_POLICIES.register(
    "distribution",
    lambda value: DistributionThinkTime(value),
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
        value.ready_weight, value.new_session_weight
    ),
)
ADMISSION_POLICIES.register(
    "fixed-session-arrival-rate",
    lambda value: FixedSessionArrivalRateAdmission(
        value.session_rate, value.arrival, value.burstiness
    ),
)
ADMISSION_POLICIES.register(
    "historical-session-arrival",
    lambda value: HistoricalSessionArrivalAdmission(value.time_scale),
)

for _ready_selection in ReadyDispatch:
    READY_SELECTION_POLICIES.register(
        _ready_selection.value,
        lambda value, mode=_ready_selection: ReadySelectionPolicy(
            mode,
            session_reselection_probability=value.get(
                "session_reselection_probability", 0.0
            ),
        ),
    )

for _error_action in SessionErrorAction:
    ERROR_POLICIES.register(
        _error_action.value,
        lambda _value, action=_error_action: SessionErrorPolicy(action),
    )
