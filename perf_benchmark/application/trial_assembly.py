from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Protocol

from perf_benchmark.application.selection_assembly import (
    SelectionAssemblyService,
    release_selection_artifacts,
)
from perf_benchmark.application.plugin_execution import reconstruct_plugin_config
from perf_benchmark.application.tuner import (
    AdaptiveSloSearch,
    CapacitySearchSnapshot,
    TrialObservation,
)
from perf_benchmark.config.models import (
    ClosedLoopTrialsConfig,
    FixedActiveSessionsTrialsConfig,
    FirstTurnWarmupPluginConfig,
    HistoricalTrialsConfig,
    OpenLoopTrialsConfig,
    SessionRequestRateTrialsConfig,
    RequestCountWarmupPluginConfig,
    RequestRatioWarmupPluginConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
    MeasuredCandidateDemand,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.results.quality_config import TrialMetricCriterionConfig
from perf_benchmark.scheduling.models import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import (
    ContextMode,
    CriteriaLogic,
    ExhaustionPolicy,
    SelectionPoolRef,
    SelectionRef,
    WarmupKind,
)
from perf_benchmark.application.dataset_preparation import PreparedDataset
from perf_benchmark.core.adaptive_budget import AdaptiveBudgetEnvelope, calculate_adaptive_budget
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.application.trial_allocation import (
    AllocationResult,
    RankRange,
    SelectionAllocator,
    TrialAllocation,
    TrialDescriptor,
    WarmupDemand,
)
from perf_benchmark.datasets.preparation.media import MediaLimits


SchedulingWorkload = (
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig
)


def canonical_execution_workload(config) -> SchedulingWorkload:
    trials = config.trials
    if isinstance(trials, ClosedLoopTrialsConfig):
        return FixedConcurrencyConfig(
            concurrency=max(trials.concurrencies),
            duration_s=trials.max_duration_seconds,
            on_exhaustion=ExhaustionPolicy.STOP,
        )
    exhaustion = (
        ExhaustionPolicy.CYCLE
        if trials.allocation.on_exhaustion == "cycle"
        else ExhaustionPolicy.STOP
    )
    if isinstance(trials, OpenLoopTrialsConfig):
        cap = trials.safety_cap if trials.safety_cap is not None else "unlimited"
        return RequestRateConfig(
            request_rate=trials.request_rate,
            arrival=trials.arrival,
            burstiness=trials.burstiness,
            max_in_flight_requests=cap,
            duration_s=trials.max_duration_seconds,
            on_exhaustion=exhaustion,
        )
    if isinstance(trials, HistoricalTrialsConfig):
        cap = trials.safety_cap if trials.safety_cap is not None else "unlimited"
        return HistoricalReplayConfig(
            time_scale=trials.time_scale,
            max_in_flight_requests=cap,
            duration_s=trials.max_duration_seconds,
            on_exhaustion=exhaustion,
        )
    if isinstance(trials, FixedActiveSessionsTrialsConfig):
        return FixedActiveSessionsConfig(
            active_sessions=trials.active_sessions,
            max_in_flight_requests=trials.max_in_flight_requests,
            think_time=trials.think_time,
            context=trials.context,
            skip_first_turn=trials.skip_first_turn,
            max_request_turns=trials.max_request_turns,
            error_policy=trials.error_policy,
            max_turn_retries=trials.max_turn_retries,
            duration_s=trials.max_duration_seconds,
        )
    if isinstance(trials, SessionRequestRateTrialsConfig):
        return SessionRequestRateConfig(
            request_rate=trials.request_rate,
            arrival=trials.arrival,
            burstiness=trials.burstiness,
            max_active_sessions=trials.max_active_sessions,
            max_in_flight_requests=trials.max_in_flight_requests,
            think_time=trials.think_time,
            context=trials.context,
            skip_first_turn=trials.skip_first_turn,
            max_request_turns=trials.max_request_turns,
            error_policy=trials.error_policy,
            max_turn_retries=trials.max_turn_retries,
            ready_selection=trials.ready_selection,
            session_reselection_probability=trials.session_reselection_probability,
            session_admission=trials.session_admission,
            duration_s=trials.max_duration_seconds,
        )
    raise TypeError(f"unsupported canonical Trials config: {type(trials).__name__}")


def canonical_selection_config(config) -> SelectionConfigModel:
    return config.selection


@dataclass(frozen=True, slots=True)
class TrialDescription:
    trial_id: str
    workload: SchedulingWorkload
    input_tokens: int | None = None
    output_tokens: int | None = None
    point_id: str | None = None
    repetition_index: int = 1

    @property
    def allocation_capacity(self) -> int | None:
        if isinstance(self.workload, FixedConcurrencyConfig):
            return self.workload.concurrency
        if isinstance(self.workload, (RequestRateConfig, HistoricalReplayConfig)):
            cap = self.workload.max_in_flight_requests
            return cap if isinstance(cap, int) else None
        return getattr(
            self.workload, "active_sessions", getattr(self.workload, "max_active_sessions", None)
        )

    @property
    def input_condition(self) -> str:
        return "none" if self.input_tokens is None else f"input_tokens={self.input_tokens}"


def _descriptor(trial: TrialDescription, config) -> TrialDescriptor:
    point = trial.point_id or trial.trial_id
    point_group = point if config.allocation.points == "disjoint" else "all-points"
    repetition_group = (
        point_group
        if config.allocation.repetitions == "reuse"
        else f"repetition-{trial.repetition_index:03d}"
    )
    return TrialDescriptor(
        trial.trial_id,
        trial.allocation_capacity,
        0,
        point_group,
        repetition_group,
    )


@dataclass(frozen=True, slots=True)
class WarmupPlan:
    kind: WarmupKind
    concurrency: int
    count: int | None = None
    ratio: float | None = None

    def __post_init__(self) -> None:
        if self.concurrency <= 0:
            raise ValueError("warmup concurrency must be positive")
        if self.kind is WarmupKind.DISABLED:
            if self.count not in {None, 0} or self.ratio is not None:
                raise ValueError("disabled warmup cannot declare count or ratio")
        elif self.kind in {WarmupKind.REQUEST_COUNT, WarmupKind.FIRST_TURN}:
            if self.count is None or self.count <= 0 or self.ratio is not None:
                raise ValueError(f"{self.kind} warmup requires a positive count")
        elif self.ratio is None or not 0 < self.ratio <= 1 or self.count is not None:
            raise ValueError("request-ratio warmup requires ratio in (0, 1]")

    def demand(self, trial_id: str) -> WarmupDemand:
        return WarmupDemand(
            trial_id,
            0 if self.kind is WarmupKind.DISABLED else self.count,
            ratio=self.ratio,
        )


ExecutableTrialPlan = NamedTuple(
    "ExecutableTrialPlan",
    [("trial_id", str), ("workload", SchedulingWorkload), ("warmup", WarmupPlan),
     ("allocation", TrialAllocation), ("input_condition", str), ("output_tokens", int | None),
     ("allocation_hash", str), ("point_id", str | None), ("repetition_index", int)],
)
ExecutableTrialPlan.__new__.__defaults__ = ("none", None, "", None, 1)


TrialAssemblyPlan = NamedTuple(
    "TrialAssemblyPlan",
    [("trials", tuple[ExecutableTrialPlan, ...]), ("allocation", AllocationResult),
     ("plugin_bindings", tuple[PluginBinding, ...])],
)
ExecutableTrialEntry = NamedTuple(
    "ExecutableTrialEntry", [("plan", ExecutableTrialPlan), ("selection", SelectionRef)]
)


# Public execution value; the allocation and sweep plan types remain assembly internals.
PreparedTrial = ExecutableTrialEntry


PreparationSnapshot = NamedTuple(
    "PreparationSnapshot",
    [("initial_plans", tuple[ExecutableTrialPlan, ...]), ("selections", tuple[SelectionRef, ...]),
     ("plugin_bindings", tuple[PluginBinding, ...]), ("max_in_flight_requests", int),
     ("capacity_search", CapacitySearchSnapshot | None)],
)
PreparationSnapshot.__new__.__defaults__ = (None,)


class TrialPlannerSlot(Protocol):
    def plan(self, run_id: str, workload: SchedulingWorkload) -> tuple[TrialDescription, ...]: ...


class WarmupPlannerSlot(Protocol):
    def plan(self, trial: TrialDescription) -> WarmupPlan: ...


class CanonicalTrialPlannerPlugin:
    def __init__(self, config: TrialPlannerPluginConfig) -> None:
        self.config = config

    def plan(self, run_id: str, workload: SchedulingWorkload) -> tuple[TrialDescription, ...]:
        expected = {
            "closed-loop": FixedConcurrencyConfig,
            "open-loop": RequestRateConfig,
            "historical": HistoricalReplayConfig,
            "fixed-active-sessions": FixedActiveSessionsConfig,
            "session-request-rate": SessionRequestRateConfig,
        }[self.config.kind]
        if not isinstance(workload, expected):
            raise ValueError(f"{self.config.kind} Trials require {expected.__name__}")
        points = self.config.point_capacities
        descriptions = []
        for point_number, concurrency in enumerate(points, start=1):
            point_id = f"{run_id}-point-{point_number:04d}"
            for repetition in range(1, self.config.repetitions + 1):
                trial_id = (
                    f"{run_id}-trial-{point_number:04d}"
                    if self.config.repetitions == 1
                    else f"{point_id}-rep-{repetition:03d}"
                )
                if isinstance(workload, FixedConcurrencyConfig):
                    point_workload = workload.model_copy(update={"concurrency": concurrency})
                elif isinstance(workload, FixedActiveSessionsConfig):
                    point_workload = workload.model_copy(update={"active_sessions": concurrency})
                elif isinstance(workload, SessionRequestRateConfig):
                    point_workload = workload.model_copy(
                        update={"max_active_sessions": concurrency}
                    )
                else:
                    point_workload = workload.model_copy(
                        update={
                            "max_in_flight_requests": (
                                concurrency if concurrency is not None else "unlimited"
                            )
                        }
                    )
                descriptions.append(
                    TrialDescription(
                        trial_id,
                        point_workload,
                        point_id=point_id,
                        repetition_index=repetition,
                    )
                )
        return tuple(descriptions)


class WarmupPlannerPlugin:
    def __init__(self, config: WarmupPlannerPluginConfig) -> None:
        self.config = config

    def plan(self, _trial: TrialDescription) -> WarmupPlan:
        return WarmupPlan(
            WarmupKind(self.config.kind),
            concurrency=getattr(self.config, "concurrency", 1),
            count=0 if self.config.kind == "disabled" else getattr(self.config, "count", None),
            ratio=getattr(self.config, "ratio", None),
        )


TRIAL_PLANNERS = PluginRegistry[type[TrialPlannerSlot]]("trial-planner")
for _trial_kind in (
    "closed-loop",
    "open-loop",
    "historical",
    "fixed-active-sessions",
    "session-request-rate",
):
    TRIAL_PLANNERS.register(_trial_kind, CanonicalTrialPlannerPlugin)

WARMUP_PLANNERS = PluginRegistry[type[WarmupPlannerSlot]]("warmup-planner")
for _warmup_kind in ("disabled", "request-count", "request-ratio", "first-turn"):
    WARMUP_PLANNERS.register(_warmup_kind, WarmupPlannerPlugin)


def resolve_warmup_config(
    workload: SchedulingWorkload,
    warmup: WarmupPlannerPluginConfig | None,
) -> WarmupPlannerPluginConfig:
    if warmup is not None:
        return warmup
    if isinstance(workload, (FixedConcurrencyConfig, RequestRateConfig, HistoricalReplayConfig)):
        return RequestCountWarmupPluginConfig()
    return FirstTurnWarmupPluginConfig()


class TrialAssemblyService:
    def __init__(
        self,
        *,
        selection: SelectionConfigModel,
        workload: SchedulingWorkload,
        bindings: tuple[PluginBinding, PluginBinding],
        measured_demand: MeasuredCandidateDemand | None = None,
    ) -> None:
        independent = isinstance(
            workload, (FixedConcurrencyConfig, RequestRateConfig, HistoricalReplayConfig)
        )
        session = isinstance(workload, (FixedActiveSessionsConfig, SessionRequestRateConfig))
        if not independent and not session:
            raise ValueError(f"unsupported workload for Trial assembly: {type(workload).__name__}")
        self.selection = selection
        self.measured_demand = measured_demand
        self.workload = workload
        frozen_trial_config = reconstruct_plugin_config(bindings[0], TrialPlannerPluginConfig)
        frozen_warmup_config = reconstruct_plugin_config(bindings[1], WarmupPlannerPluginConfig)
        self.trial_config = frozen_trial_config
        self.warmup_config = frozen_warmup_config
        if isinstance(self.warmup_config, FirstTurnWarmupPluginConfig) and not session:
            raise ValueError("first-turn warmup requires a Session workload")
        if (
            isinstance(
                self.warmup_config,
                (RequestCountWarmupPluginConfig, RequestRatioWarmupPluginConfig),
            )
            and not independent
        ):
            raise ValueError("request warmup requires an independent-request workload")
        expected = (frozen_trial_config.kind, frozen_warmup_config.kind)
        if tuple(binding.name for binding in bindings) != expected:
            raise ValueError("ComponentGraph Trial/Warmup Planners do not match effective config")
        self.trial_config = frozen_trial_config
        self.warmup_config = frozen_warmup_config
        self.plugin_bindings = bindings
        self.trial_planner = bindings[0].factory(frozen_trial_config)
        self.warmup_planner = bindings[1].factory(frozen_warmup_config)
        TRIAL_PLANNERS.freeze()
        WARMUP_PLANNERS.freeze()

    def describe(self, *, run_id: str) -> tuple[TrialDescription, ...]:
        return self.trial_planner.plan(run_id, self.workload)

    def allocate(
        self,
        selection: SelectionPoolRef,
        descriptions: tuple[TrialDescription, ...],
        *,
        measured_allocation: str | None = None,
    ) -> TrialAssemblyPlan:
        warmups = tuple(self.warmup_planner.plan(trial) for trial in descriptions)
        allocator = SelectionAllocator(
            measured_count=(
                self.measured_demand.count if self.measured_demand is not None else None
            ),
            measured_count_multiplier=(
                self.measured_demand.multiplier if self.measured_demand is not None else None
            ),
            measured_allocation=measured_allocation or "disjoint",
        )
        allocation = allocator.allocate_selection(
            selection,
            tuple(_descriptor(trial, self.trial_config) for trial in descriptions),
            tuple(
                warmup_plan.demand(trial.trial_id)
                for trial, warmup_plan in zip(descriptions, warmups)
            ),
            input_condition=(descriptions[0].input_condition if descriptions else "none"),
            on_exhaustion=self.trial_config.allocation.on_exhaustion,
        )
        by_trial = {item.trial_id: item for item in allocation.allocations}
        unlimited = getattr(self.trial_config, "safety_cap", 0) is None
        return TrialAssemblyPlan(
            tuple(
                ExecutableTrialPlan(
                    trial.trial_id,
                    (
                        trial.workload.model_copy(
                            update={
                                "max_in_flight_requests": max(
                                    1,
                                    by_trial[trial.trial_id].warmup.count
                                    + by_trial[trial.trial_id].measured.count,
                                )
                            }
                        )
                        if unlimited
                        else trial.workload
                    ),
                    warmup_plan,
                    by_trial[trial.trial_id],
                    trial.input_condition,
                    trial.output_tokens,
                    allocation.allocation_hash,
                    trial.point_id,
                    trial.repetition_index,
                )
                for trial, warmup_plan in zip(descriptions, warmups)
            ),
            allocation,
            self.plugin_bindings,
        )

    def required_units(self, descriptions: tuple[TrialDescription, ...]) -> int | None:
        if self.measured_demand is None:
            return None
        allocator = SelectionAllocator(
            measured_count=self.measured_demand.count,
            measured_count_multiplier=self.measured_demand.multiplier,
            measured_allocation="disjoint",
        )
        return allocator.required_units(
            tuple(_descriptor(item, self.trial_config) for item in descriptions),
            tuple(self.warmup_planner.plan(item).demand(item.trial_id) for item in descriptions),
        )

class PreparedTrialRun:
    def __init__(
        self,
        *,
        entries: tuple[ExecutableTrialEntry, ...] = (),
        selections: tuple[SelectionRef, ...] = (),
        plugin_bindings: tuple[PluginBinding, ...],
        max_in_flight_requests: int | None = None,
        adaptive_cursor=None,
        stop_enabled: bool = False,
    ) -> None:
        self._entries = iter(entries)
        self._issued: set[str] = set()
        self._recorded: set[str] = set()
        self._plugin_bindings = tuple(plugin_bindings)
        self._initial_plans = tuple(entry.plan for entry in entries)
        selections = tuple(selections) + tuple(entry.selection for entry in entries)
        self._selections = tuple(
            {selection.selection_id: selection for selection in selections}.values()
        )
        self._max_in_flight_requests = (
            max_in_flight_requests
            if max_in_flight_requests is not None
            else max(
                (
                    getattr(entry.plan.workload, "max_in_flight_requests", None)
                    or getattr(entry.plan.workload, "concurrency", 0)
                    for entry in entries
                ),
                default=0,
            )
        )
        self._adaptive_cursor = adaptive_cursor
        self._stop_enabled = stop_enabled
        self._stopped = False
        self._point_expected: dict[str, int] = {}
        self._point_observations: dict[str, list[TrialObservation]] = {}
        for entry in entries:
            point = entry.plan.point_id or entry.plan.trial_id
            self._point_expected[point] = self._point_expected.get(point, 0) + 1

    def next_entry(self) -> PreparedTrial | None:
        if self._stopped:
            return None
        if self._adaptive_cursor is not None:
            return self._adaptive_cursor.next_entry()
        entry = next(self._entries, None)
        if entry is not None:
            if entry.plan.trial_id in self._issued:
                raise RuntimeError(f"Trial was issued more than once: {entry.plan.trial_id}")
            self._issued.add(entry.plan.trial_id)
        return entry

    def release_artifacts(self) -> tuple[BaseException, ...]:
        return release_selection_artifacts(*self._selections)

    def record(
        self,
        entry: PreparedTrial,
        observation: TrialObservation,
    ) -> None:
        if not isinstance(entry, PreparedTrial):
            raise TypeError("PreparedTrialRun.record requires a PreparedTrial")
        if self._adaptive_cursor is not None:
            self._adaptive_cursor.record(entry, observation)
            return
        trial_id = entry.plan.trial_id
        if trial_id not in self._issued:
            raise ValueError(f"Trial was not issued by this PreparedTrialRun: {trial_id}")
        if trial_id in self._recorded:
            raise ValueError(f"Trial was already recorded: {trial_id}")
        if not isinstance(observation, TrialObservation):
            raise TypeError("PreparedTrialRun.record requires a TrialObservation")
        self._recorded.add(trial_id)
        if observation.hard_failure is not None:
            self._stopped = True
            return
        if self._stop_enabled:
            point = entry.plan.point_id or entry.plan.trial_id
            observations = self._point_observations.setdefault(point, [])
            observations.append(observation)
            if len(observations) >= self._point_expected.get(point, 1):
                hard_failure = any(item.hard_failure for item in observations)
                if hard_failure or all(
                    item.stop_passed and item.qualified for item in observations
                ):
                    self._stopped = True

    @property
    def snapshot(self) -> PreparationSnapshot:
        return PreparationSnapshot(
            self._initial_plans,
            self._selections,
            self._plugin_bindings,
            self._max_in_flight_requests,
            None if self._adaptive_cursor is None else self._adaptive_cursor.snapshot(),
        )


class _AdaptiveAllocationPool:
    """Allocate dynamic SLO points from the frozen worst-case candidate pool."""

    def __init__(
        self,
        *,
        selection: SelectionRef,
        budget: AdaptiveBudgetEnvelope,
        measured_count: int | None,
        measured_count_multiplier: int | None,
        points: str,
        repetitions: str,
        on_exhaustion: str,
    ) -> None:
        self.selection = selection
        self.budget = budget
        self.measured_count = measured_count
        self.measured_count_multiplier = measured_count_multiplier
        self.points = points
        self.repetitions = repetitions
        self.on_exhaustion = on_exhaustion
        self._warmup_cursor = 0
        self._measured_cursor = budget.warmup_reserved
        self._warmup_groups: dict[str, tuple[int, int]] = {}
        self._groups: dict[str, tuple[int, int]] = {}

    def _measured_units(self, concurrency: int) -> int:
        if self.measured_count_multiplier is not None:
            return concurrency * self.measured_count_multiplier
        if self.measured_count is not None:
            return self.measured_count
        raise ValueError("adaptive SLO requires a finite measured candidate demand")

    def _group_key(self, point_id: str, repetition: int) -> str:
        point_group = "all-points" if self.points == "reuse" else point_id
        return point_group if self.repetitions == "reuse" else f"{point_group}:rep-{repetition:03d}"

    def claim(
        self,
        *,
        trial_id: str,
        point_id: str,
        repetition: int,
        concurrency: int,
        warmup: WarmupPlan,
    ) -> TrialAllocation:
        measured_count = self._measured_units(concurrency)
        warmup_count = warmup.demand(trial_id).count_for(measured_count)
        warmup_key = self._group_key(point_id, repetition)
        warmup_group = self._warmup_groups.get(warmup_key)
        if warmup_group is None:
            reserve = (
                warmup.demand(trial_id).count_for(
                    self._measured_units(self.budget.maximum_concurrency)
                )
                if self.points == "reuse"
                else warmup_count
            )
            warmup_group = (self._warmup_cursor, reserve)
            self._warmup_groups[warmup_key] = warmup_group
            self._warmup_cursor += reserve
            if self._warmup_cursor > self.budget.warmup_reserved:
                raise ValueError("adaptive SLO warmup allocation exceeded its frozen envelope")
        warmup_range = RankRange(warmup_group[0], warmup_count)
        key = self._group_key(point_id, repetition)
        group = self._groups.get(key)
        if group is None:
            start = self._measured_cursor
            # The envelope reserves the largest candidate demand for each
            # possible group. Future points can therefore never overlap it.
            reserve = (
                self.budget.maximum_concurrency * self.measured_count_multiplier
                if self.points == "reuse" and self.measured_count_multiplier is not None
                else measured_count
            )
            self._groups[key] = (start, reserve)
            self._measured_cursor += reserve
            group = (start, reserve)
        measured_range = RankRange(group[0], measured_count)
        if (
            self.on_exhaustion == "fail"
            and measured_range.stop > self.selection.manifest.selected_count
        ):
            raise ValueError(
                "adaptive SLO allocation exhausted the frozen Selection: "
                f"required={self.budget.required_units}; "
                f"available={self.selection.manifest.selected_count}"
            )
        allocation = TrialAllocation(trial_id, warmup_range, measured_range)
        if self.on_exhaustion == "cycle":
            return TrialAllocation(
                trial_id,
                warmup_range,
                measured_range,
                self.selection.rank_hash(warmup_range.start, warmup_range.count, cycle=True),
                self.selection.rank_hash(measured_range.start, measured_range.count, cycle=True),
            )
        result = AllocationResult(
            (allocation,),
            self.selection.manifest.selected_count,
            self.budget.warmup_reserved,
            self.budget.measured_reserved,
        )
        return SelectionAllocator().freeze(self.selection, result).allocations[0]


class _AdaptiveTrialCursor:
    def __init__(
        self,
        *,
        selection: SelectionRef,
        run_id: str,
        workload: SchedulingWorkload,
        trial_config,
        warmup_planner: WarmupPlannerSlot,
        budget: AdaptiveBudgetEnvelope,
        criteria,
        stop_criteria,
    ) -> None:
        slo = trial_config.slo
        self.selection = selection
        self.run_id = run_id
        self.workload = workload
        self.trial_config = trial_config
        self.warmup_planner = warmup_planner
        seeds = (
            trial_config.concurrencies
            if isinstance(trial_config.concurrencies, tuple)
            else (trial_config.concurrencies,)
        )
        self.search = AdaptiveSloSearch(
            seeds,
            method=slo.method,
            concurrency_tolerance=slo.concurrency_tolerance,
            criteria=criteria,
            stop=stop_criteria,
        )
        demand = trial_config.measured_candidates_count
        self.pool = _AdaptiveAllocationPool(
            selection=selection,
            budget=budget,
            measured_count=demand.count,
            measured_count_multiplier=demand.multiplier,
            points=trial_config.allocation.points,
            repetitions=trial_config.allocation.repetitions,
            on_exhaustion=trial_config.allocation.on_exhaustion,
        )
        self._point_index = 0
        self._active_concurrency: int | None = None
        self._active_point_id: str | None = None
        self._next_repetition = 1
        self._observations: list[TrialObservation] = []

    def next_entry(self) -> PreparedTrial | None:
        if self._active_concurrency is None:
            concurrency = self.search.next_concurrency()
            if concurrency is None:
                return None
            self._point_index += 1
            self._active_concurrency = concurrency
            self._active_point_id = f"{self.run_id}-point-{self._point_index:04d}"
            self._next_repetition = 1
            self._observations.clear()
        assert self._active_concurrency is not None
        assert self._active_point_id is not None
        repetition = self._next_repetition
        trial_id = (
            f"{self.run_id}-trial-{self._point_index:04d}"
            if self.trial_config.repetitions == 1
            else f"{self._active_point_id}-rep-{repetition:03d}"
        )
        point_workload = (
            self.workload.model_copy(update={"concurrency": self._active_concurrency})
            if isinstance(self.workload, FixedConcurrencyConfig)
            else self.workload.model_copy(
                update={"max_in_flight_requests": self._active_concurrency}
            )
        )
        description = TrialDescription(
            trial_id,
            point_workload,
            point_id=self._active_point_id,
            repetition_index=repetition,
        )
        warmup = self.warmup_planner.plan(description)
        allocation = self.pool.claim(
            trial_id=trial_id,
            point_id=self._active_point_id,
            repetition=repetition,
            concurrency=self._active_concurrency,
            warmup=warmup,
        )
        workload = description.workload
        plan = ExecutableTrialPlan(
            trial_id,
            workload,
            warmup,
            allocation,
            description.input_condition,
            description.output_tokens,
            self._allocation_hash(allocation),
            self._active_point_id,
            repetition,
        )
        return ExecutableTrialEntry(plan, self.selection)

    def record(self, entry: PreparedTrial, observation: TrialObservation) -> None:
        if self._active_point_id != entry.plan.point_id or entry.plan.repetition_index != self._next_repetition:
            raise ValueError("adaptive SLO result does not match pending point")
        self._observations.append(observation)
        self._next_repetition += 1
        if observation.hard_failure is not None:
            self.search.record(self._active_concurrency, observation)
            self._active_concurrency = None
            self._active_point_id = None
            self._observations.clear()
            return
        if self._next_repetition <= self.trial_config.repetitions:
            return
        hard_failure = next((item.hard_failure for item in self._observations if item.hard_failure), None)
        aggregate = TrialObservation(
            slo_passed=all(item.slo_passed for item in self._observations),
            stop_passed=all(item.stop_passed for item in self._observations),
            values={
                key: math.fsum(float(item.values[key]) for item in self._observations) / len(self._observations)
                for key in sorted(set.intersection(*(set(item.values) for item in self._observations)))
            },
            qualified=all(item.qualified for item in self._observations),
            hard_failure=hard_failure,
        )
        self.search.record(self._active_concurrency, aggregate)
        self._active_concurrency = None
        self._active_point_id = None
        self._observations.clear()

    def snapshot(self) -> CapacitySearchSnapshot:
        return self.search.snapshot()

    @staticmethod
    def _allocation_hash(allocation: TrialAllocation) -> str:
        payload = {
            "warmup": [allocation.warmup.start, allocation.warmup.count, allocation.warmup_ids_hash],
            "measured": [allocation.measured.start, allocation.measured.count, allocation.measured_ids_hash],
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def prepare_trial_run(
    prepared: PreparedDataset,
    *,
    run_id: str,
    work_dir: str | Path,
    selection: SelectionConfigModel,
    measured_demand: MeasuredCandidateDemand | None = None,
    workload: SchedulingWorkload,
    capacity_criteria: tuple[TrialMetricCriterionConfig, ...],
    capacity_logic: CriteriaLogic,
    component_graph,
    protocol: str = "openai-chat",
    protocol_capabilities=None,
    seed: int = 2024,
    token_counter: object | None = None,
    media_limits: MediaLimits,
) -> PreparedTrialRun:
    service = TrialAssemblyService(
        selection=selection,
        workload=workload,
        measured_demand=measured_demand,
        bindings=tuple(
            component_graph.plugin(slot) for slot in ("trial-planner", "warmup-planner")
        ),
    )
    if service.trial_config.slo is not None:
        budget = _adaptive_budget(service)
        selection_service = SelectionAssemblyService(
            work_dir,
            selection,
            required_units=budget.required_units,
            allow_shortfall=service.trial_config.allocation.on_exhaustion == "cycle",
            minimum_turns=2 if getattr(workload, "skip_first_turn", False) else 1,
            protocol=protocol,
            protocol_capabilities=protocol_capabilities,
            seed=seed,
            token_counter=token_counter,
            media_limits=media_limits,
            context_mode=_context_mode(workload),
        )
        pool = selection_service.select(prepared, run_id=run_id)
        published: SelectionPoolRef | SelectionRef = pool
        try:
            if not pool.manifest.selected_count:
                raise ValueError("adaptive SLO allocation cannot cycle an empty Selection")
            selected = selection_service.materialize(prepared, pool)
            published = selected
            stop = service.trial_config.stop
            cursor = _AdaptiveTrialCursor(
                selection=selected,
                run_id=run_id,
                workload=workload,
                trial_config=service.trial_config,
                warmup_planner=service.warmup_planner,
                budget=budget,
                criteria=service.trial_config.slo.criteria,
                stop_criteria=() if stop is None else stop.criteria,
            )
            return PreparedTrialRun(
                selections=(selected,),
                plugin_bindings=service.plugin_bindings,
                max_in_flight_requests=(
                    None
                    if getattr(service.trial_config, "safety_cap", 0) is None
                    else budget.maximum_concurrency
                ),
                adaptive_cursor=cursor,
            )
        except BaseException as error:
            _release_failed_selection(published, error)
            raise
    max_in_flight_requests = _max_in_flight(workload)
    descriptions = service.describe(run_id=run_id)
    required_units = (
        None
        if service.trial_config.allocation.on_exhaustion == "cycle"
        else service.required_units(descriptions)
    )
    selection_service = SelectionAssemblyService(
        work_dir,
        selection,
        required_units=required_units,
        minimum_turns=2 if getattr(workload, "skip_first_turn", False) else 1,
        protocol=protocol,
        protocol_capabilities=protocol_capabilities,
        seed=seed,
        token_counter=token_counter,
        media_limits=media_limits,
        context_mode=_context_mode(workload),
    )
    pool = selection_service.select(prepared, run_id=run_id)
    published = pool
    try:
        assembled = service.allocate(pool, descriptions)
        selected = selection_service.materialize(prepared, pool)
        published = selected
        return PreparedTrialRun(
            entries=tuple(
                ExecutableTrialEntry(plan, selected) for plan in assembled.trials
            ),
            plugin_bindings=assembled.plugin_bindings,
            max_in_flight_requests=max(
                (_max_in_flight(plan.workload) for plan in assembled.trials),
                default=max_in_flight_requests,
            ),
            stop_enabled=service.trial_config.stop is not None,
        )
    except BaseException as error:
        _release_failed_selection(published, error)
        raise


def _release_failed_selection(
    selection: SelectionPoolRef | SelectionRef, error: BaseException
) -> None:
    cleanup_errors = release_selection_artifacts(selection)
    if cleanup_errors:
        error.cleanup_failures = (
            *getattr(error, "cleanup_failures", ()), *cleanup_errors
        )


def _context_mode(workload) -> ContextMode:
    context = getattr(workload, "context", None)
    if context is None:
        return ContextMode.RECORDED_SNAPSHOT
    modes = {
        "recorded": ContextMode.RECORDED_SNAPSHOT,
        "append-actual-output": ContextMode.LIVE_TEXT_CONTINUATION,
    }
    try:
        return modes[context.kind]
    except KeyError as error:
        raise ValueError(f"unknown Context mode: {context.kind!r}") from error


def _adaptive_budget(service: TrialAssemblyService) -> AdaptiveBudgetEnvelope:
    trials = service.trial_config
    slo = trials.slo
    assert slo is not None
    demand = trials.measured_candidates_count
    warmup = service.warmup_config
    seeds = trials.concurrencies if isinstance(trials.concurrencies, tuple) else (trials.concurrencies,)
    common = {
        "concurrencies": seeds,
        "method": slo.method,
        "concurrency_tolerance": slo.concurrency_tolerance,
        "measured_allocation": trials.allocation.points,
        "warmup_kind": warmup.kind,
        "warmup_count": getattr(warmup, "count", 0),
        "warmup_ratio": getattr(warmup, "ratio", None),
        "repetitions": trials.repetitions,
        "repetition_allocation": (
            "same_selection"
            if trials.allocation.repetitions == "reuse"
            else "disjoint_selection"
        ),
    }
    if demand.multiplier is not None:
        return calculate_adaptive_budget(
            **common,
            measured_count_multiplier=demand.multiplier,
        )

    # A fixed demand still follows the same search path, but its measured
    # reserve does not grow with concurrency.
    path = calculate_adaptive_budget(
        **common,
        measured_count_multiplier=1,
    )
    assert demand.count is not None
    point_groups = 1 if trials.allocation.points == "reuse" else path.maximum_trials
    repetition_groups = 1 if trials.allocation.repetitions == "reuse" else trials.repetitions
    if warmup.kind == "disabled":
        warmup_per_trial = 0
    elif warmup.kind in {"request-count", "first-turn"}:
        warmup_per_trial = warmup.count
    else:
        from fractions import Fraction

        from perf_benchmark.core.adaptive_budget import ceil_fraction

        warmup_per_trial = ceil_fraction(demand.count, Fraction(str(warmup.ratio)))
    return AdaptiveBudgetEnvelope(
        maximum_concurrency=path.maximum_concurrency,
        maximum_trials=path.maximum_trials,
        warmup_reserved=warmup_per_trial * point_groups * repetition_groups,
        measured_reserved=demand.count * point_groups * repetition_groups,
    )


def _max_in_flight(workload: SchedulingWorkload) -> int:
    value = (
        getattr(workload, "max_in_flight_requests", None)
        or getattr(workload, "concurrency", None)
        or getattr(workload, "max_active_sessions", None)
        or getattr(workload, "active_sessions", None)
        or 1
    )
    return 0 if value == "unlimited" else int(value)
