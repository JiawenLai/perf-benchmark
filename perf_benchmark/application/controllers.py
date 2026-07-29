from __future__ import annotations

from dataclasses import dataclass

from perf_benchmark.config import (
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
)
from perf_benchmark.core.plugins import PluginRegistry
from perf_benchmark.core.memory import mb_to_bytes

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
from perf_benchmark.engine.trial import CapacityArrival, HistoricalArrival

THINK_TIME_POLICIES = PluginRegistry("think-time-policy")
CONTEXT_POLICIES = PluginRegistry("context-policy")
ADMISSION_POLICIES = PluginRegistry("admission-policy")
CONTROLLERS = PluginRegistry("workload-controller")


@dataclass(frozen=True, slots=True)
class IndependentResolutionInput:
    admission_name: str
    arrival: CapacityArrival | RequestRateArrival | HistoricalArrival
    max_in_flight: int
    duration_s: float | None
    identity_items: tuple[tuple[str, object], ...]


class FixedConcurrencyModeAdapter:
    def __call__(
        self,
        value: FixedConcurrencyConfig,
        _state: object | None,
        _plugins: tuple[object, ...] = (),
    ) -> IndependentResolutionInput:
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
    def __call__(
        self,
        value: RequestRateConfig,
        _state: object | None,
        _plugins: tuple[object, ...] = (),
    ) -> IndependentResolutionInput:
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
    def __call__(
        self,
        value: HistoricalReplayConfig,
        _state: object | None,
        _plugins: tuple[object, ...] = (),
    ) -> IndependentResolutionInput:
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


@dataclass(frozen=True, slots=True)
class FixedActiveSessionsPolicyParts:
    active_sessions: int
    max_in_flight: int
    think_time: object
    context: object
    error_policy: SessionErrorPolicy
    skip_first_turn: bool
    max_request_turns: int | None
    first_turn_state: object | None
    duration_s: float | None


@dataclass(frozen=True, slots=True)
class SessionRequestRatePolicyParts:
    request_rate: float
    arrival: object
    max_active_sessions: int
    max_in_flight: int
    think_time: object
    context: object
    admission: object
    error_policy: SessionErrorPolicy
    ready_dispatch: object
    burstiness: float
    seed: int
    skip_first_turn: bool
    max_request_turns: int | None
    first_turn_state: object | None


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


def _plugin_factory(plugins, category, registry, name):
    found = next((item.factory for item in plugins if item.category == category), None)
    return found or registry.resolve(name).factory


def _session_policies(workload, plugins=()):
    return (
        _plugin_factory(
            plugins, "think-time-policy", THINK_TIME_POLICIES, workload.think_time.kind
        )(workload.think_time),
        _plugin_factory(plugins, "context-policy", CONTEXT_POLICIES, workload.context.kind)(
            workload.context
        ),
        SessionErrorPolicy(workload.error_policy, workload.max_turn_retries),
    )


def _active_sessions(value, state, plugins=()):
    think_time, context, error_policy = _session_policies(value, plugins)
    return FixedActiveSessionsPolicyParts(
        value.active_sessions,
        value.max_in_flight_requests,
        think_time,
        context,
        error_policy,
        value.skip_first_turn,
        value.max_request_turns,
        state,
        value.duration_s,
    )


def _session_rate(value, state, plugins=()):
    think_time, context, error_policy = _session_policies(value, plugins)
    return SessionRequestRatePolicyParts(
        value.request_rate,
        value.arrival,
        value.max_active_sessions,
        value.max_in_flight_requests,
        think_time,
        context,
        _plugin_factory(
            plugins, "admission-policy", ADMISSION_POLICIES, value.session_admission.kind
        )(value.session_admission),
        error_policy,
        value.ready_dispatch,
        value.burstiness,
        value.seed,
        value.skip_first_turn,
        value.max_request_turns,
        state,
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
CONTROLLERS.register("fixed-active-sessions", _active_sessions)
CONTROLLERS.register("session-request-rate", _session_rate)


def resolve_policy_parts(workload, first_turn_state=None, plugin=None, plugins=()):
    factory = plugin.factory if plugin is not None else CONTROLLERS.resolve(workload.kind).factory
    return factory(workload, first_turn_state, plugins)
