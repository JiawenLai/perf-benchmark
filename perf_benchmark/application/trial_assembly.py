from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import median
from typing import NamedTuple, Protocol

from perf_benchmark.application.selection_assembly import (
    SelectionAssemblyService,
    configured_selection_bindings,
)
from perf_benchmark.application.plugin_execution import reconstruct_plugin_config
from perf_benchmark.application.tuner import (
    CapacitySearch,
    CapacitySearchSnapshot,
    SEARCH_CANDIDATES,
    TrialObservation,
)
from perf_benchmark.results.quality import MetricCriterion, evaluate_criteria
from perf_benchmark.config.models import (
    ClosedLoopTrialsConfig,
    DisabledWarmupPluginConfig as DisabledWarmupPluginConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FirstTurnWarmupPluginConfig,
    HistoricalReplayConfig,
    InputTokenRangeSelectorPluginConfig,
    RequestCountWarmupPluginConfig,
    RequestRatioWarmupPluginConfig,
    RequestRateConfig,
    SelectionConfigModel,
    SessionRequestRateConfig,
    SingleTrialPlannerPluginConfig,
    SweepTrialPlannerPluginConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
    TrialMetricCriterionConfig,
)
from perf_benchmark.core.adaptive_budget import (
    AdaptiveBudgetEnvelope,
    calculate_adaptive_budget,
)
from perf_benchmark.core.models import (
    CriteriaLogic,
    PreparedDataset,
    SearchMethod,
    SelectionRef,
    SweepMode,
    TrialDataPolicy,
    WarmupKind,
)
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.datasets.pipeline.allocation import (
    AllocationResult,
    RankRange,
    SelectionAllocator,
    TrialAllocation,
    TrialDescriptor,
    WarmupDemand,
    require_selection_capacity,
)


IndependentWorkload = FixedConcurrencyConfig | RequestRateConfig | HistoricalReplayConfig
SessionWorkload = FixedActiveSessionsConfig | SessionRequestRateConfig
SchedulingWorkload = IndependentWorkload | SessionWorkload


@dataclass(frozen=True, slots=True)
class TrialDescription:
    trial_id: str
    workload: SchedulingWorkload
    input_tokens: int | None = None
    output_tokens: int | None = None
    point_id: str | None = None
    repetition_index: int = 1

    @property
    def concurrency(self) -> int | None:
        return getattr(
            self.workload, "concurrency", getattr(self.workload, "active_sessions", None)
        )

    @property
    def input_condition(self) -> str:
        return "none" if self.input_tokens is None else f"input_tokens={self.input_tokens}"


def _descriptor(trial: TrialDescription, config) -> TrialDescriptor:
    fixed = isinstance(trial.workload, (FixedConcurrencyConfig, FixedActiveSessionsConfig))
    if isinstance(config, ClosedLoopTrialsConfig):
        point = trial.point_id or trial.trial_id
        point_group = point if config.allocation.points == "disjoint" else "all-points"
        repetition_group = (
            point_group
            if config.allocation.repetitions == "reuse"
            else f"repetition-{trial.repetition_index:03d}"
        )
        return TrialDescriptor(
            trial.trial_id,
            trial.concurrency,
            0,
            point_group,
            repetition_group,
        )
    same = (
        isinstance(config, SweepTrialPlannerPluginConfig)
        and config.repetition_allocation == "same_selection"
    )
    return TrialDescriptor(
        trial.trial_id,
        trial.concurrency,
        trial.concurrency if fixed else 0,
        trial.point_id if trial.point_id and not same else None,
        trial.point_id if trial.point_id and same else None,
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


AdaptiveTrialAllocation = NamedTuple(
    "AdaptiveTrialAllocation",
    [("trial_id", str), ("warmup", RankRange), ("measured", RankRange)],
)


class _AdaptiveSweepClaims:
    def __init__(
        self,
        *,
        budget: AdaptiveBudgetEnvelope,
        measured_allocation: TrialDataPolicy,
        measured_count_multiplier: int,
        warmup_count: int = 0,
        warmup_ratio: float | None = None,
        eligible_count: int | None = None,
        repetition_allocation: str = "same_selection",
    ) -> None:
        for invalid, message in (
            (measured_count_multiplier <= 0 or warmup_count < 0,
             "adaptive measured multiplier must be positive and warmup count nonnegative"),
            (warmup_ratio is not None and not 0 < warmup_ratio <= 1,
             "adaptive warmup ratio must be in (0, 1]"),
            (warmup_ratio is not None and bool(warmup_count),
             "adaptive warmup count and ratio are mutually exclusive"),
        ):
            if invalid:
                raise ValueError(message)
        if eligible_count is not None:
            require_selection_capacity(
                eligible_count=eligible_count,
                warmup_reserved=budget.warmup_reserved,
                measured_reserved=budget.measured_reserved,
                label="Adaptive Selection allocation",
            )
        self.budget = budget
        self.measured_allocation = TrialDataPolicy(measured_allocation)
        self.multiplier = measured_count_multiplier
        self.warmup_count = warmup_count
        self.warmup_ratio = None if warmup_ratio is None else Fraction(str(warmup_ratio))
        self._warmup_cursor = 0
        self._measured_cursor = budget.warmup_reserved
        self._claimed: set[str] = set()
        self.repetition_allocation = repetition_allocation
        self._measured_groups: dict[str, RankRange] = {}
        self._allocator = SelectionAllocator(
            measured_count_multiplier=measured_count_multiplier,
            measured_allocation=measured_allocation,
        )

    @property
    def unused_reserved(self) -> int:
        warmup_unused = self.budget.warmup_reserved - self._warmup_cursor
        measured_unused = (
            self.budget.measured_reserved
            if self.measured_allocation is TrialDataPolicy.REUSE
            else self.budget.required_units - self._measured_cursor
        )
        return warmup_unused + measured_unused

    def claim(
        self, trial_id: str, *, concurrency: int, reuse_group: str | None = None
    ) -> AdaptiveTrialAllocation:
        if not trial_id or trial_id in self._claimed:
            raise ValueError(f"adaptive Trial claim must have a unique ID: {trial_id!r}")
        if concurrency <= 0:
            raise ValueError("adaptive Trial concurrency must be positive")
        descriptor = TrialDescriptor(trial_id, concurrency)
        measured_count = self._allocator.measured_units(
            descriptor, self.budget.required_units
        )
        demand = WarmupDemand(
            trial_id,
            self.warmup_count if self.warmup_ratio is None else None,
            None if self.warmup_ratio is None else float(self.warmup_ratio),
        )
        warmup_count = demand.count_for(measured_count)
        warmup = RankRange(self._warmup_cursor, warmup_count)
        if warmup.stop > self.budget.warmup_reserved:
            raise ValueError("adaptive warmup reserve exhausted")
        grouped = self._measured_groups.get(reuse_group) if reuse_group is not None else None
        measured_start = (
            grouped.start
            if grouped is not None
            else self.budget.warmup_reserved
            if self.measured_allocation is TrialDataPolicy.REUSE
            else self._measured_cursor
        )
        measured = RankRange(measured_start, measured_count)
        if measured.stop > self.budget.required_units:
            raise ValueError("adaptive measured reserve exhausted")
        self._warmup_cursor = warmup.stop
        if grouped is None and reuse_group is not None:
            self._measured_groups[reuse_group] = measured
        if self.measured_allocation is TrialDataPolicy.DISJOINT and grouped is None:
            self._measured_cursor = measured.stop
        self._claimed.add(trial_id)
        return AdaptiveTrialAllocation(trial_id, warmup, measured)


class TrialPlannerSlot(Protocol):
    def plan(self, run_id: str, workload: SchedulingWorkload) -> tuple[TrialDescription, ...]: ...


class WarmupPlannerSlot(Protocol):
    def plan(self, trial: TrialDescription) -> WarmupPlan: ...


class SingleTrialPlannerPlugin:
    def __init__(self, config: SingleTrialPlannerPluginConfig) -> None:
        self.output_tokens = config.output_tokens

    def plan(self, run_id: str, workload: SchedulingWorkload) -> tuple[TrialDescription, ...]:
        return (
            TrialDescription(
                f"{run_id}-trial-0001",
                workload,
                output_tokens=self.output_tokens,
            ),
        )


class SweepTrialPlannerPlugin:
    def __init__(self, config: SweepTrialPlannerPluginConfig) -> None:
        self.config = config

    def plan(self, run_id: str, workload: SchedulingWorkload) -> tuple[TrialDescription, ...]:
        if not isinstance(workload, FixedConcurrencyConfig):
            raise ValueError("fixed Sweep requires a fixed-concurrency workload")
        descriptions = []
        point_number = 0
        for pair in self.config.length_pairs or (None,):
            for concurrency in self.config.concurrencies:
                point_number += 1
                point_id = f"{run_id}-point-{point_number:04d}"
                for repetition in range(1, self.config.repetitions + 1):
                    trial_id = (
                        f"{run_id}-trial-{point_number:04d}"
                        if self.config.repetitions == 1
                        else f"{point_id}-rep-{repetition:03d}"
                    )
                    descriptions.append(
                        TrialDescription(
                            trial_id,
                            workload.model_copy(update={"concurrency": concurrency}),
                            input_tokens=None if pair is None else pair[0],
                            output_tokens=(
                                self.config.output_tokens if pair is None else pair[1]
                            ),
                            point_id=point_id,
                            repetition_index=repetition,
                        )
                    )
        return tuple(descriptions)

    def build_capacity_search(
        self,
        capacity_criteria: tuple[TrialMetricCriterionConfig, ...],
        capacity_logic: CriteriaLogic,
    ) -> CapacitySearch:
        candidate = SEARCH_CANDIDATES[SearchMethod(self.config.search_method)](
            self.config,
            capacity_criteria,
            capacity_logic,
        )
        return CapacitySearch(self.config.concurrencies, candidate)


class ClosedLoopTrialPlannerPlugin:
    def __init__(self, config: ClosedLoopTrialsConfig) -> None:
        self.config = config

    def plan(self, run_id: str, workload: SchedulingWorkload) -> tuple[TrialDescription, ...]:
        if not isinstance(workload, FixedConcurrencyConfig):
            raise ValueError("closed-loop Trials require independent request workload units")
        descriptions = []
        for point_number, concurrency in enumerate(self.config.concurrencies, start=1):
            point_id = f"{run_id}-point-{point_number:04d}"
            for repetition in range(1, self.config.repetitions + 1):
                trial_id = (
                    f"{run_id}-trial-{point_number:04d}"
                    if self.config.repetitions == 1
                    else f"{point_id}-rep-{repetition:03d}"
                )
                descriptions.append(
                    TrialDescription(
                        trial_id,
                        workload.model_copy(update={"concurrency": concurrency}),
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
TRIAL_PLANNERS.register("closed-loop", ClosedLoopTrialPlannerPlugin)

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
    ) -> None:
        independent = isinstance(
            workload, (FixedConcurrencyConfig, RequestRateConfig, HistoricalReplayConfig)
        )
        session = isinstance(workload, (FixedActiveSessionsConfig, SessionRequestRateConfig))
        if not independent and not session:
            raise ValueError(f"unsupported workload for Trial assembly: {type(workload).__name__}")
        self.selection = selection
        self.workload = workload
        frozen_trial_config = reconstruct_plugin_config(bindings[0], TrialPlannerPluginConfig)
        frozen_warmup_config = reconstruct_plugin_config(bindings[1], WarmupPlannerPluginConfig)
        self.trial_config = frozen_trial_config
        if isinstance(self.trial_config, SweepTrialPlannerPluginConfig) and not isinstance(
            workload, FixedConcurrencyConfig
        ):
            raise ValueError("fixed Sweep requires a fixed-concurrency workload")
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
        selection: SelectionRef,
        descriptions: tuple[TrialDescription, ...],
        *,
        measured_allocation: str | None = None,
    ) -> TrialAssemblyPlan:
        warmups = tuple(self.warmup_planner.plan(trial) for trial in descriptions)
        allocator = SelectionAllocator(
            measured_count=(
                self.selection.measured_count
                if self.selection.measured_count_multiplier is None
                else None
            ),
            measured_count_multiplier=self.selection.measured_count_multiplier,
            measured_allocation=measured_allocation or self.selection.measured_allocation,
        )
        allocation = allocator.allocate_selection(
            selection,
            tuple(_descriptor(trial, self.trial_config) for trial in descriptions),
            tuple(
                warmup_plan.demand(trial.trial_id)
                for trial, warmup_plan in zip(descriptions, warmups)
            ),
            input_condition=(descriptions[0].input_condition if descriptions else "none"),
        )
        by_trial = {item.trial_id: item for item in allocation.allocations}
        return TrialAssemblyPlan(
            tuple(
                ExecutableTrialPlan(
                    trial.trial_id,
                    trial.workload,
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
        if (
            self.selection.measured_count == "all"
            or (self.selection.measured_count is None and self.selection.measured_count_multiplier is None)
        ):
            return None
        allocator = SelectionAllocator(
            measured_count=self.selection.measured_count,
            measured_count_multiplier=self.selection.measured_count_multiplier,
            measured_allocation=self.selection.measured_allocation,
        )
        return allocator.required_units(
            tuple(_descriptor(item, self.trial_config) for item in descriptions),
            tuple(self.warmup_planner.plan(item).demand(item.trial_id) for item in descriptions),
        )

    def plan(self, selection: SelectionRef, *, run_id: str) -> TrialAssemblyPlan:
        return self.allocate(selection, self.describe(run_id=run_id))


def configured_trial_assembly(
    *,
    selection: SelectionConfigModel,
    workload: SchedulingWorkload,
    trials: TrialPlannerPluginConfig | None = None,
    warmup: WarmupPlannerPluginConfig | None = None,
) -> TrialAssemblyService:
    """Compose Trial Planner bindings before constructing the execution service."""

    trial_config = trials or SingleTrialPlannerPluginConfig()
    warmup_config = resolve_warmup_config(workload, warmup)
    bindings = (
        TRIAL_PLANNERS.binding(
            trial_config.kind,
            config=trial_config.model_dump(
                mode="json", exclude={"kind"}, exclude_none=True
            ),
            order=0,
        ),
        WARMUP_PLANNERS.binding(
            warmup_config.kind,
            config=warmup_config.model_dump(mode="json", exclude={"kind"}),
            order=1,
        ),
    )
    return TrialAssemblyService(selection=selection, workload=workload, bindings=bindings)


def adaptive_sweep_budget(
    selection: SelectionConfigModel,
    trials: SweepTrialPlannerPluginConfig,
    warmup: WarmupPlannerPluginConfig,
    capacity_criteria: tuple[TrialMetricCriterionConfig, ...],
) -> AdaptiveBudgetEnvelope:
    if trials.mode is not SweepMode.ADAPTIVE or not capacity_criteria:
        raise ValueError("adaptive Sweep budget requires adaptive mode and capacity criteria")
    if selection.measured_count_multiplier is None:
        raise ValueError("adaptive Sweep requires selection.measured_count_multiplier")
    return calculate_adaptive_budget(
        concurrencies=trials.concurrencies,
        search_method=trials.search_method,
        concurrency_tolerance=trials.concurrency_tolerance,
        measured_count_multiplier=selection.measured_count_multiplier,
        measured_allocation=selection.measured_allocation,
        warmup_kind=warmup.kind,
        warmup_count=getattr(warmup, "count", 0),
        warmup_ratio=getattr(warmup, "ratio", None),
        repetitions=trials.repetitions,
        repetition_allocation=trials.repetition_allocation,
    )


class _AdaptiveSweepCursor:
    def __init__(
        self,
        *,
        selection: SelectionRef,
        selection_config: SelectionConfigModel,
        workload: FixedConcurrencyConfig,
        trials: SweepTrialPlannerPluginConfig,
        warmup: WarmupPlannerPluginConfig,
        capacity_criteria: tuple[TrialMetricCriterionConfig, ...],
        run_id: str,
        capacity_logic: CriteriaLogic,
        trial_planner: SweepTrialPlannerPlugin,
        warmup_planner: WarmupPlannerSlot,
    ) -> None:
        budget = adaptive_sweep_budget(selection_config, trials, warmup, capacity_criteria)
        self.pool = _AdaptiveSweepClaims(
            budget=budget,
            measured_allocation=selection_config.measured_allocation,
            measured_count_multiplier=selection_config.measured_count_multiplier,
            warmup_count=getattr(warmup, "count", 0),
            warmup_ratio=getattr(warmup, "ratio", None),
            eligible_count=selection.manifest.selected_count,
            repetition_allocation=trials.repetition_allocation,
        )
        self.selection = selection
        self.search = trial_planner.build_capacity_search(capacity_criteria, capacity_logic)
        self.workload = workload
        self.run_id = run_id
        self.warmup = warmup_planner.plan(TrialDescription("adaptive-warmup", workload))
        self.trials = trials
        self.capacity_criteria = tuple(
            MetricCriterion(item.metric, item.operator, item.threshold)
            for item in capacity_criteria
        )
        self.capacity_logic = capacity_logic
        self._point_index = 0
        self._active_concurrency: int | None = None
        self._active_point_id: str | None = None
        self._next_repetition = 1
        self._observations: list[TrialObservation] = []

    def next_plan(self) -> ExecutableTrialPlan | None:
        if self._active_concurrency is None:
            concurrency = self.search.next_concurrency()
            if concurrency is None:
                return None
            self._point_index += 1
            self._active_concurrency = concurrency
            self._active_point_id = f"{self.run_id}-point-{self._point_index:04d}"
            self._next_repetition = 1
            self._observations.clear()
        concurrency = self._active_concurrency
        point_id = self._active_point_id
        assert point_id is not None
        repetition = self._next_repetition
        trial_id = (
            f"{self.run_id}-trial-{self._point_index:04d}"
            if self.trials.repetitions == 1
            else f"{point_id}-rep-{repetition:03d}"
        )
        reuse_group = (
            point_id if self.trials.repetition_allocation == "same_selection" else None
        )
        claimed = self.pool.claim(
            trial_id, concurrency=concurrency, reuse_group=reuse_group
        )
        allocation = TrialAllocation(
            trial_id,
            claimed.warmup,
            claimed.measured,
        )
        frozen = SelectionAllocator().freeze(
            self.selection,
            AllocationResult(
                (allocation,),
                self.selection.manifest.selected_count,
                claimed.warmup.count,
                claimed.measured.count,
            ),
        )
        item = frozen.allocations[0]
        return ExecutableTrialPlan(
            trial_id,
            self.workload.model_copy(update={"concurrency": concurrency}),
            self.warmup,
            item,
            output_tokens=self.trials.output_tokens,
            allocation_hash=frozen.allocation_hash,
            point_id=point_id,
            repetition_index=repetition,
        )

    def record(
        self,
        plan: ExecutableTrialPlan,
        *,
        capacity_passed: bool,
        sweep_guard_passed: bool = True,
        values: dict[str, float] | None = None,
        qualified: bool = True,
    ) -> None:
        if (
            plan.point_id != self._active_point_id
            or plan.workload.concurrency != self._active_concurrency
            or plan.repetition_index != self._next_repetition
        ):
            raise ValueError("adaptive repetition result does not match the pending point")
        self._observations.append(
            TrialObservation(capacity_passed, sweep_guard_passed, values or {}, qualified)
        )
        self._next_repetition += 1
        if self._next_repetition <= self.trials.repetitions:
            return
        valid = [item for item in self._observations if item.qualified]
        metric_names = {name for item in valid for name in item.values}
        robust_values = {
            name: float(median(samples))
            for name in metric_names
            if len(samples := [item.values[name] for item in valid if name in item.values])
            >= self.trials.min_valid_repetitions
        }
        criteria_available = all(
            criterion.metric in robust_values for criterion in self.capacity_criteria
        )
        enough = len(valid) >= self.trials.min_valid_repetitions
        robust_capacity = (
            evaluate_criteria(
                robust_values,
                self.capacity_criteria,
                self.capacity_logic,
                threshold_tolerance_pct=self.trials.threshold_tolerance_pct,
            ).passed
            if criteria_available and enough else False
        )
        robust_guard = (
            sum(item.sweep_guard_passed for item in valid) * 2 >= len(valid)
            if valid
            else False
        )
        self.search.record(
            plan.workload.concurrency,
            TrialObservation(
                robust_capacity,
                robust_guard,
                robust_values,
                enough and criteria_available,
            ),
        )
        self._active_concurrency = None
        self._active_point_id = None


def _prepare_sweep(
    prepared: PreparedDataset,
    *,
    run_id: str,
    work_dir: str | Path,
    selection: SelectionConfigModel,
    workload: SchedulingWorkload,
    trials: SweepTrialPlannerPluginConfig,
    warmup: WarmupPlannerPluginConfig,
    capacity_criteria: tuple[TrialMetricCriterionConfig, ...],
    capacity_logic: CriteriaLogic,
    component_graph,
    service: TrialAssemblyService,
    protocol: str,
    protocol_capabilities,
) -> PreparedTrialRun:
    # The service owns the binding-reconstructed planner configs for every mode.
    trials = service.trial_config
    warmup = service.warmup_config
    if trials.mode is SweepMode.FIXED:
        descriptions = service.describe(run_id=run_id)
        grouped: dict[int | None, list[TrialDescription]] = {}
        for description in descriptions:
            grouped.setdefault(description.input_tokens, []).append(description)
        entries = {}
        for input_tokens, group in grouped.items():
            point_selection = selection
            if input_tokens is not None:
                point_selection = selection.model_copy(
                    update={
                        "selectors": (
                            InputTokenRangeSelectorPluginConfig(
                                minimum=input_tokens, maximum=input_tokens
                            ),
                            *selection.selectors,
                        )
                    }
                )
            bindings = configured_selection_bindings(point_selection)
            suffix = "all" if input_tokens is None else f"input-{input_tokens}"
            selected = SelectionAssemblyService(
                Path(work_dir) / suffix,
                bindings,
                required_units=service.required_units(tuple(group)),
                minimum_turns=2 if getattr(workload, "skip_first_turn", False) else 1,
                protocol=protocol,
                protocol_capabilities=protocol_capabilities,
            ).apply(prepared, run_id=f"{run_id}-{suffix}")
            allocated = service.allocate(selected, tuple(group))
            entries.update(
                {plan.trial_id: PreparedTrial(plan, selected) for plan in allocated.trials}
            )
        return PreparedTrialRun(
            entries=tuple(entries[item.trial_id] for item in descriptions),
            plugin_bindings=service.plugin_bindings,
            max_in_flight_requests=max(trials.concurrencies),
        )
    required_units = adaptive_sweep_budget(
        selection, trials, warmup, capacity_criteria
    ).required_units
    selected = SelectionAssemblyService(
        work_dir,
        configured_selection_bindings(selection),
        required_units=required_units,
        minimum_turns=2 if getattr(workload, "skip_first_turn", False) else 1,
        protocol=protocol,
        protocol_capabilities=protocol_capabilities,
    ).apply(prepared, run_id=run_id)
    planner = service.trial_planner
    if not isinstance(planner, SweepTrialPlannerPlugin):
        raise TypeError("Sweep binding did not create SweepTrialPlannerPlugin")
    adaptive = _AdaptiveSweepCursor(
        selection=selected,
        selection_config=selection,
        workload=workload,
        trials=trials,
        warmup=warmup,
        capacity_criteria=capacity_criteria,
        run_id=run_id,
        capacity_logic=capacity_logic,
        trial_planner=planner,
        warmup_planner=service.warmup_planner,
    )
    return PreparedTrialRun(
        adaptive=adaptive,
        plugin_bindings=service.plugin_bindings,
        max_in_flight_requests=max(trials.concurrencies),
    )


class PreparedTrialRun:
    def __init__(
        self,
        *,
        entries: tuple[ExecutableTrialEntry, ...] = (),
        adaptive: _AdaptiveSweepCursor | None = None,
        plugin_bindings: tuple[PluginBinding, ...],
        max_in_flight_requests: int | None = None,
    ) -> None:
        self._adaptive = adaptive
        self._entries = iter(entries)
        self._issued: set[str] = set()
        self._recorded: set[str] = set()
        self._plugin_bindings = tuple(plugin_bindings)
        self._initial_plans = tuple(entry.plan for entry in entries)
        selections = (
            tuple(entry.selection for entry in entries)
            if self._adaptive is None
            else (self._adaptive.selection,)
        )
        self._selections = tuple(
            {selection.selection_id: selection for selection in selections}.values()
        )
        self._max_in_flight_requests = max_in_flight_requests or max(
            (
                getattr(entry.plan.workload, "max_in_flight_requests", None)
                or getattr(entry.plan.workload, "concurrency", 0)
                for entry in entries
            ),
            default=0,
        )

    def next_entry(self) -> PreparedTrial | None:
        if self._adaptive is not None:
            plan = self._adaptive.next_plan()
            entry = None if plan is None else PreparedTrial(plan, self._adaptive.selection)
        else:
            entry = next(self._entries, None)
        if entry is not None:
            if entry.plan.trial_id in self._issued:
                raise RuntimeError(f"Trial was issued more than once: {entry.plan.trial_id}")
            self._issued.add(entry.plan.trial_id)
        return entry

    def record(
        self,
        entry: PreparedTrial,
        observation: TrialObservation,
    ) -> None:
        if not isinstance(entry, PreparedTrial):
            raise TypeError("PreparedTrialRun.record requires a PreparedTrial")
        trial_id = entry.plan.trial_id
        if trial_id not in self._issued:
            raise ValueError(f"Trial was not issued by this PreparedTrialRun: {trial_id}")
        if trial_id in self._recorded:
            raise ValueError(f"Trial was already recorded: {trial_id}")
        if not isinstance(observation, TrialObservation):
            raise TypeError("PreparedTrialRun.record requires a TrialObservation")
        self._recorded.add(trial_id)
        if self._adaptive is None:
            return
        self._adaptive.record(
            entry.plan,
            capacity_passed=observation.capacity_passed,
            sweep_guard_passed=observation.sweep_guard_passed,
            values=dict(observation.values),
            qualified=observation.qualified,
        )

    @property
    def snapshot(self) -> PreparationSnapshot:
        return PreparationSnapshot(
            self._initial_plans,
            self._selections,
            self._plugin_bindings,
            self._max_in_flight_requests,
            None if self._adaptive is None else self._adaptive.search.snapshot(),
        )


def prepare_trial_run(
    prepared: PreparedDataset,
    *,
    run_id: str,
    work_dir: str | Path,
    selection: SelectionConfigModel,
    workload: SchedulingWorkload,
    capacity_criteria: tuple[TrialMetricCriterionConfig, ...],
    capacity_logic: CriteriaLogic,
    component_graph,
    protocol: str = "openai-chat",
    protocol_capabilities=None,
) -> PreparedTrialRun:
    service = TrialAssemblyService(
        selection=selection,
        workload=workload,
        bindings=tuple(
            component_graph.plugin(slot) for slot in ("trial-planner", "warmup-planner")
        ),
    )
    trials = service.trial_config
    warmup = service.warmup_config
    if isinstance(trials, SweepTrialPlannerPluginConfig):
        return _prepare_sweep(
            prepared,
            run_id=run_id,
            work_dir=work_dir,
            selection=selection,
            workload=workload,
            trials=trials,
            warmup=warmup,
            capacity_criteria=capacity_criteria,
            capacity_logic=capacity_logic,
            component_graph=component_graph,
            service=service,
            protocol=protocol,
            protocol_capabilities=protocol_capabilities,
        )
    max_in_flight_requests = _max_in_flight(workload)
    required_units = service.required_units(service.describe(run_id=run_id))
    selected = SelectionAssemblyService(
        work_dir,
        configured_selection_bindings(selection),
        required_units=required_units,
        minimum_turns=2 if getattr(workload, "skip_first_turn", False) else 1,
        protocol=protocol,
        protocol_capabilities=protocol_capabilities,
    ).apply(prepared, run_id=run_id)
    assembled = service.plan(selected, run_id=run_id)
    return PreparedTrialRun(
        entries=tuple(ExecutableTrialEntry(plan, selected) for plan in assembled.trials),
        plugin_bindings=assembled.plugin_bindings,
        max_in_flight_requests=max_in_flight_requests,
    )


def _max_in_flight(workload: SchedulingWorkload) -> int:
    return int(
        getattr(workload, "max_in_flight_requests", None)
        or getattr(workload, "concurrency", None)
        or getattr(workload, "max_active_sessions", None)
        or getattr(workload, "active_sessions", None)
        or 1
    )
