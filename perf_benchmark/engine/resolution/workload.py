"""Workload policy composition, owned by the Workload Plugin domain."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import NamedTuple

from pydantic import BaseModel

from perf_benchmark.scheduling.specs import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)

from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.models import (
    ArrivalKind,
    ExhaustionPolicy,
    ReadyDispatch,
    SessionErrorAction,
)
from perf_benchmark.core.freeze import copy_value

from perf_benchmark.engine.policies.admission import AlwaysAdmit
from perf_benchmark.engine.policies.arrival import RequestRateArrival
from perf_benchmark.engine.policies.session import (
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
from perf_benchmark.engine.kernel.trial import (
    CapacityArrival,
    HistoricalArrival,
    ReadySelectionPolicy,
    SessionExecutionOptions,
)

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ResolutionBinding:
    """Engine-owned provenance for resolved scheduling policies.

    This is deliberately structural and separate from ``PluginActivation``:
    private workload policies are not Plugins and never enter the Host Catalog.
    """

    name: str
    plugin: str
    version: str
    scope: str
    config: Mapping[str, object]
    criticality: str
    provides: tuple[str, ...]
    factory: object | None = None
    order: int = 0
    manifest: Mapping[str, object] = MappingProxyType({})

    def __post_init__(self) -> None:
        if not self.name or not self.plugin or not self.provides:
            raise ValueError("resolution binding identity must not be empty")
        object.__setattr__(self, "config", copy_value(self.config, frozen=True))
        object.__setattr__(self, "provides", tuple(self.provides))
        object.__setattr__(self, "manifest", copy_value(self.manifest, frozen=True))

    @property
    def category(self) -> str:
        return self.provides[0]

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "plugin": self.plugin,
            "version": self.version,
            "scope": self.scope,
            "config": copy_value(self.config, frozen=False),
            "criticality": self.criticality,
            "provides": list(self.provides),
            "manifest": copy_value(self.manifest, frozen=False),
        }

ARRIVAL_POLICIES: dict[str, object] = {}
THINK_TIME_POLICIES: dict[str, object] = {}
CONTEXT_POLICIES: dict[str, object] = {}
ADMISSION_POLICIES: dict[str, object] = {}
READY_SELECTION_POLICIES: dict[str, object] = {}
ERROR_POLICIES: dict[str, object] = {}
CONTROLLERS: dict[str, object] = {}


def controller(name: str, *, unit_kind: str):
    def decorate(factory):
        setattr(factory, "unit_kind", unit_kind)
        CONTROLLERS[name] = factory
        _LOG.debug(
            "workload_resolution_controller_registered name=%s unit_kind=%s factory=%s",
            name,
            unit_kind,
            factory.__name__,
        )
        return factory

    return decorate


IndependentResolutionInput = NamedTuple(
    "IndependentResolutionInput",
    [
        ("admission_name", str),
        ("arrival", CapacityArrival | RequestRateArrival | HistoricalArrival),
        ("max_in_flight", int | str),
        ("duration_s", float | None),
        ("identity_items", tuple[tuple[str, object], ...]),
    ],
)


FixedActiveSessionsResolutionInput = NamedTuple(
    "FixedActiveSessionsResolutionInput",
    [
        ("active_sessions", int),
        ("max_in_flight", int),
        ("skip_first_turn", bool),
        ("max_request_turns", int | None),
        ("ready_selection", ReadyDispatch),
        ("session_reselection_probability", float),
        ("duration_s", float | None),
    ],
)
SessionRequestRateResolutionInput = NamedTuple(
    "SessionRequestRateResolutionInput",
    [
        ("request_rate", float),
        ("arrival", ArrivalKind),
        ("max_active_sessions", int),
        ("max_in_flight", int),
        ("admission_name", str),
        ("ready_selection", ReadyDispatch),
        ("session_reselection_probability", float),
        ("burstiness", float),
        ("skip_first_turn", bool),
        ("max_request_turns", int | None),
        ("duration_s", float | None),
    ],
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


ARRIVAL_POLICIES["capacity"] = lambda value: CapacityArrival(
    value["limit"],
    None if value.get("duration_s") is None else int(value["duration_s"] * 1_000_000_000),
)
for _arrival_kind in ArrivalKind:
    ARRIVAL_POLICIES[_arrival_kind.value] = lambda value, kind=_arrival_kind: RequestRateArrival(
        value["rate"], kind, value["burstiness"]
    )
ARRIVAL_POLICIES["historical"] = lambda value: HistoricalArrival(
    value["time_scale"], bool(value.get("cycle", False))
)

THINK_TIME_POLICIES["zero"] = lambda _value: ZeroThinkTime()
THINK_TIME_POLICIES["fixed"] = lambda value: FixedThinkTime(value.seconds)
THINK_TIME_POLICIES["distribution"] = lambda value: DistributionThinkTime(value)
THINK_TIME_POLICIES["recorded-completion-gap"] = lambda _value: RecordedCompletionGapThinkTime()
THINK_TIME_POLICIES["arrival-gap-approximation"] = lambda _value: ArrivalGapApproximationThinkTime()
CONTEXT_POLICIES["append-actual-output"] = lambda value: AppendActualOutputPolicy(
    mb_to_bytes(value.max_mb, "context.max_mb")
)
CONTEXT_POLICIES["recorded"] = lambda _value: RecordedContextPolicy()
ADMISSION_POLICIES["always-admit"] = lambda _value: AlwaysAdmit()
ADMISSION_POLICIES["weighted-ready-vs-new"] = lambda value: WeightedReadyVsNewAdmission(
    value.ready_weight, value.new_session_weight
)
ADMISSION_POLICIES["fixed-session-arrival-rate"] = lambda value: FixedSessionArrivalRateAdmission(
    value.session_rate, value.arrival, value.burstiness
)
ADMISSION_POLICIES["historical-session-arrival"] = lambda value: HistoricalSessionArrivalAdmission(
    value.time_scale
)

for _ready_selection in ReadyDispatch:
    READY_SELECTION_POLICIES[_ready_selection.value] = lambda value, mode=_ready_selection: (
        ReadySelectionPolicy(
            mode,
            session_reselection_probability=value.get("session_reselection_probability", 0.0),
        )
    )

for _error_action in SessionErrorAction:
    ERROR_POLICIES[_error_action.value] = lambda _value, action=_error_action: SessionErrorPolicy(
        action
    )


SchedulingWorkload = (
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig
)


ResolutionPlan = NamedTuple(
    "ResolutionPlan",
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
class WorkloadResolution:
    plan: ResolutionPlan
    private_bindings: tuple[ResolutionBinding, ...]


def resolve_workload(workload: SchedulingWorkload) -> WorkloadResolution:
    _LOG.info(
        "workload_resolution_begin workload_kind=%s workload_type=%s",
        workload.kind,
        type(workload).__name__,
    )
    def binding(category, factories, name, config, order=None):
        return ResolutionBinding(
            name=name,
            plugin=name,
            version="1",
            scope="execution",
            config=config,
            criticality="required",
            provides=(category,),
            factory=factories[name],
            order=0 if order is None else order,
        )

    controller = binding(
        "workload-controller", CONTROLLERS, workload.kind, workload.model_dump(mode="json"), 0
    )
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
                    **({"cycle": True} if workload.on_exhaustion is ExhaustionPolicy.CYCLE else {}),
                },
            )
            if isinstance(plan.arrival, HistoricalArrival)
            else (
                plan.arrival.arrival.value,
                {"rate": plan.arrival.request_rate, "burstiness": plan.arrival.burstiness},
            )
        )
    )
    sources["arrival-policy"] = binding(
        "arrival-policy", ARRIVAL_POLICIES, arrival_name, arrival_config
    )
    sources["ready-selection-policy"] = (
        binding(
            "ready-selection-policy",
            READY_SELECTION_POLICIES,
            plan.ready_selection.value,
            {"session_reselection_probability": plan.session_reselection_probability},
        )
        if plan.ready_selection is not None
        else ResolutionBinding(
            name="not-applicable",
            plugin="not-applicable",
            version="1",
            scope="execution",
            config={},
            criticality="required",
            provides=("ready-selection-policy",),
        )
    )
    if plan.session_options is not None:
        sources.update(
            {
                "think-time-policy": binding(
                    "think-time-policy",
                    THINK_TIME_POLICIES,
                    workload.think_time.kind,
                    workload.think_time.model_dump(mode="json"),
                ),
                "context-policy": binding(
                    "context-policy",
                    CONTEXT_POLICIES,
                    workload.context.kind,
                    workload.context.model_dump(mode="json"),
                ),
                "error-policy": binding(
                    "error-policy",
                    ERROR_POLICIES,
                    workload.error_policy.value,
                    {},
                ),
            }
        )
    else:
        sources.update(
            {
                category: ResolutionBinding(
                    name="not-applicable",
                    plugin="not-applicable",
                    version="1",
                    scope="execution",
                    config={},
                    criticality="required",
                    provides=(category,),
                )
                for category in ("think-time-policy", "context-policy", "error-policy")
            }
        )
    if plan.admission_name is not None:
        sources["admission-policy"] = binding(
            "admission-policy",
            ADMISSION_POLICIES,
            plan.admission_name,
            dict(plan.admission_manifest),
        )
    else:
        sources["admission-policy"] = ResolutionBinding(
            name="not-applicable",
            plugin="not-applicable",
            version="1",
            scope="execution",
            config={},
            criticality="required",
            provides=("admission-policy",),
        )
    private_bindings = ordered_bindings(plan, sources, identity_items=plan.identity_items)
    result = WorkloadResolution(plan, private_bindings)
    _LOG.info(
        "workload_resolution_complete workload_kind=%s bindings=%d max_in_flight=%s "
        "max_active_sessions=%s duration_s=%s",
        workload.kind,
        len(private_bindings),
        plan.max_in_flight,
        plan.max_active_sessions,
        plan.duration_s,
    )
    return result


def _resolution_plan(
    workload: SchedulingWorkload,
    resolved: object,
) -> ResolutionPlan:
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
        return ResolutionPlan(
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
        return ResolutionPlan(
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
    return ResolutionPlan(
        RequestRateArrival(resolved.request_rate, resolved.arrival, resolved.burstiness),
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


def _duration_ns(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds * 1e9)


def binding_categories(plan: ResolutionPlan) -> tuple[str, ...]:
    return (
        "workload-controller",
        "arrival-policy",
        "admission-policy",
        "ready-selection-policy",
        "think-time-policy",
        "context-policy",
        "error-policy",
    )


def ordered_bindings(
    plan: ResolutionPlan,
    sources: dict[str, ResolutionBinding],
    *,
    identity_items: tuple[tuple[str, object], ...] | None = None,
) -> tuple[ResolutionBinding, ...]:
    resolved = []
    for index, category in enumerate(binding_categories(plan)):
        source = sources[category]
        config = (
            dict(identity_items) if index == 0 and identity_items is not None else source.config
        )
        resolved.append(replace(source, config=config, order=index))
    return tuple(resolved)
