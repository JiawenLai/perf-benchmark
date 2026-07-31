from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import Protocol

from perf_benchmark.application.selection_assembly import SelectionAssemblyService
from perf_benchmark.application.tuner import (
    CapacitySearch,
    SEARCH_CANDIDATES,
    TrialObservation,
)
from perf_benchmark.config.models import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    DisabledWarmupPluginConfig,
    FirstTurnWarmupPluginConfig,
    HistoricalReplayConfig,
    RequestCountWarmupPluginConfig,
    RequestRatioWarmupPluginConfig,
    RequestRateConfig,
    SelectionConfigModel,
    SessionRequestRateConfig,
    SingleTrialPlannerPluginConfig,
    SweepTrialPlannerPluginConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
    InputTokenRangeSelectorPluginConfig,
    TrialMetricCriterionConfig,
)
from perf_benchmark.core.adaptive_budget import (
    AdaptiveBudgetEnvelope,
    calculate_adaptive_budget,
    ceil_fraction,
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
)
from perf_benchmark.datasets.pipeline.selection_plugins import SELECTORS
from perf_benchmark.results.models import trial_metric_values


IndependentWorkload = FixedConcurrencyConfig | RequestRateConfig | HistoricalReplayConfig
SessionWorkload = FixedActiveSessionsConfig | SessionRequestRateConfig
SchedulingWorkload = IndependentWorkload | SessionWorkload


@dataclass(frozen=True, slots=True)
class TrialDescription:
    trial_id: str
    workload: SchedulingWorkload
    input_tokens: int | None = None
    output_tokens: int | None = None

    @property
    def concurrency(self) -> int | None:
        return getattr(self.workload, "concurrency", None)

    @property
    def input_condition(self) -> str:
        return "none" if self.input_tokens is None else f"input_tokens={self.input_tokens}"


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


@dataclass(frozen=True, slots=True)
class ExecutableTrialPlan:
    trial_id: str
    workload: SchedulingWorkload
    warmup: WarmupPlan
    allocation: TrialAllocation
    input_condition: str = "none"
    output_tokens: int | None = None
    allocation_hash: str = ""


@dataclass(frozen=True, slots=True)
class TrialAssemblyPlan:
    trials: tuple[ExecutableTrialPlan, ...]
    allocation: AllocationResult
    plugin_bindings: tuple[PluginBinding, ...]


@dataclass(frozen=True, slots=True)
class ExecutableTrialEntry:
    plan: ExecutableTrialPlan
    selection: SelectionRef


@dataclass(frozen=True, slots=True)
class FixedSweepAssemblyPlan:
    entries: tuple[ExecutableTrialEntry, ...]
    plugin_bindings: tuple[PluginBinding, ...]


@dataclass(frozen=True, slots=True)
class AdaptiveTrialAllocation:
    trial_id: str
    warmup: RankRange
    measured: RankRange


class AdaptiveSweepAllocationPool:
    def __init__(
        self,
        *,
        budget: AdaptiveBudgetEnvelope,
        measured_allocation: TrialDataPolicy,
        measured_count_multiplier: int,
        warmup_count: int = 0,
        warmup_ratio: float | None = None,
        eligible_count: int | None = None,
    ) -> None:
        if measured_count_multiplier <= 0 or warmup_count < 0:
            raise ValueError("adaptive measured multiplier must be positive and warmup count nonnegative")
        if warmup_ratio is not None and not 0 < warmup_ratio <= 1:
            raise ValueError("adaptive warmup ratio must be in (0, 1]")
        if warmup_ratio is not None and warmup_count:
            raise ValueError("adaptive warmup count and ratio are mutually exclusive")
        if eligible_count is not None and eligible_count < budget.required_units:
            raise ValueError(
                "Adaptive Selection allocation failed before network requests: "
                f"eligible={eligible_count}; required={budget.required_units}; "
                f"shortfall={budget.required_units - eligible_count}. Increase Selector "
                "limits or source data, reduce warmup count, or reduce "
                "selection.measured_count_multiplier."
            )
        self.budget = budget
        self.measured_allocation = TrialDataPolicy(measured_allocation)
        self.multiplier = measured_count_multiplier
        self.warmup_count = warmup_count
        self.warmup_ratio = None if warmup_ratio is None else Fraction(str(warmup_ratio))
        self._warmup_cursor = 0
        self._measured_cursor = budget.warmup_reserved
        self._claimed: set[str] = set()

    @property
    def unused_reserved(self) -> int:
        warmup_unused = self.budget.warmup_reserved - self._warmup_cursor
        measured_unused = (
            self.budget.measured_reserved
            if self.measured_allocation is TrialDataPolicy.REUSE
            else self.budget.required_units - self._measured_cursor
        )
        return warmup_unused + measured_unused

    def claim(self, trial_id: str, *, concurrency: int) -> AdaptiveTrialAllocation:
        if not trial_id or trial_id in self._claimed:
            raise ValueError(f"adaptive Trial claim must have a unique ID: {trial_id!r}")
        if concurrency <= 0:
            raise ValueError("adaptive Trial concurrency must be positive")
        measured_count = concurrency * self.multiplier
        warmup_count = self.warmup_count
        if self.warmup_ratio is not None:
            warmup_count = ceil_fraction(measured_count, self.warmup_ratio)
        warmup = RankRange(self._warmup_cursor, warmup_count)
        if warmup.stop > self.budget.warmup_reserved:
            raise ValueError("adaptive warmup reserve exhausted")
        measured_start = (
            self.budget.warmup_reserved
            if self.measured_allocation is TrialDataPolicy.REUSE
            else self._measured_cursor
        )
        measured = RankRange(measured_start, measured_count)
        if measured.stop > self.budget.required_units:
            raise ValueError("adaptive measured reserve exhausted")
        self._warmup_cursor = warmup.stop
        if self.measured_allocation is TrialDataPolicy.DISJOINT:
            self._measured_cursor = measured.stop
        self._claimed.add(trial_id)
        return AdaptiveTrialAllocation(trial_id, warmup, measured)


class TrialPlannerSlot(Protocol):
    def plan(
        self, run_id: str, workload: SchedulingWorkload
    ) -> tuple[TrialDescription, ...]: ...


class WarmupPlannerSlot(Protocol):
    def plan(self, trial: TrialDescription) -> WarmupPlan: ...


class SingleTrialPlannerPlugin:
    def __init__(self, _config: SingleTrialPlannerPluginConfig) -> None:
        pass

    def plan(
        self, run_id: str, workload: SchedulingWorkload
    ) -> tuple[TrialDescription, ...]:
        return (TrialDescription(f"{run_id}-trial-0001", workload),)


class SweepTrialPlannerPlugin:
    def __init__(self, config: SweepTrialPlannerPluginConfig) -> None:
        self.config = config

    def plan(
        self, run_id: str, workload: SchedulingWorkload
    ) -> tuple[TrialDescription, ...]:
        if not isinstance(workload, FixedConcurrencyConfig):
            raise ValueError("fixed Sweep requires a fixed-concurrency workload")
        descriptions = []
        for pair in self.config.length_pairs or (None,):
            for concurrency in self.config.concurrencies:
                descriptions.append(
                    TrialDescription(
                        f"{run_id}-trial-{len(descriptions) + 1:04d}",
                        workload.model_copy(update={"concurrency": concurrency}),
                        input_tokens=None if pair is None else pair[0],
                        output_tokens=None if pair is None else pair[1],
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


class DisabledWarmupPlugin:
    def __init__(self, _config: DisabledWarmupPluginConfig) -> None:
        pass

    def plan(self, _trial: TrialDescription) -> WarmupPlan:
        return WarmupPlan(WarmupKind.DISABLED, concurrency=1, count=0)


class RequestCountWarmupPlugin:
    def __init__(self, config: RequestCountWarmupPluginConfig) -> None:
        self.config = config

    def plan(self, _trial: TrialDescription) -> WarmupPlan:
        return WarmupPlan(
            WarmupKind.REQUEST_COUNT,
            concurrency=self.config.concurrency,
            count=self.config.count,
        )


class RequestRatioWarmupPlugin:
    def __init__(self, config: RequestRatioWarmupPluginConfig) -> None:
        self.config = config

    def plan(self, _trial: TrialDescription) -> WarmupPlan:
        return WarmupPlan(
            WarmupKind.REQUEST_RATIO,
            concurrency=self.config.concurrency,
            ratio=self.config.ratio,
        )


class FirstTurnWarmupPlugin:
    def __init__(self, config: FirstTurnWarmupPluginConfig) -> None:
        self.config = config

    def plan(self, _trial: TrialDescription) -> WarmupPlan:
        return WarmupPlan(
            WarmupKind.FIRST_TURN,
            concurrency=self.config.concurrency,
            count=self.config.count,
        )


TRIAL_PLANNERS = PluginRegistry[type[TrialPlannerSlot]]("trial-planner")
TRIAL_PLANNERS.register("single", SingleTrialPlannerPlugin)
TRIAL_PLANNERS.register("sweep", SweepTrialPlannerPlugin)

WARMUP_PLANNERS = PluginRegistry[type[WarmupPlannerSlot]]("warmup-planner")
WARMUP_PLANNERS.register("disabled", DisabledWarmupPlugin)
WARMUP_PLANNERS.register("request-count", RequestCountWarmupPlugin)
WARMUP_PLANNERS.register("request-ratio", RequestRatioWarmupPlugin)
WARMUP_PLANNERS.register("first-turn", FirstTurnWarmupPlugin)


def resolve_warmup_config(
    workload: SchedulingWorkload,
    warmup: WarmupPlannerPluginConfig | None,
) -> WarmupPlannerPluginConfig:
    if warmup is not None:
        return warmup
    if isinstance(
        workload, (FixedConcurrencyConfig, RequestRateConfig, HistoricalReplayConfig)
    ):
        return RequestCountWarmupPluginConfig()
    return FirstTurnWarmupPluginConfig()


class TrialAssemblyService:
    def __init__(
        self,
        *,
        selection: SelectionConfigModel,
        workload: SchedulingWorkload,
        trials: TrialPlannerPluginConfig | None = None,
        warmup: WarmupPlannerPluginConfig | None = None,
        component_graph=None,
    ) -> None:
        independent = isinstance(
            workload, (FixedConcurrencyConfig, RequestRateConfig, HistoricalReplayConfig)
        )
        session = isinstance(workload, (FixedActiveSessionsConfig, SessionRequestRateConfig))
        if not independent and not session:
            raise ValueError(f"unsupported workload for Trial assembly: {type(workload).__name__}")
        self.selection = selection
        self.workload = workload
        self.trial_config = trials or SingleTrialPlannerPluginConfig()
        if isinstance(self.trial_config, SweepTrialPlannerPluginConfig) and not isinstance(
            workload, FixedConcurrencyConfig
        ):
            raise ValueError("fixed Sweep requires a fixed-concurrency workload")
        self.warmup_config = resolve_warmup_config(workload, warmup)
        if isinstance(self.warmup_config, FirstTurnWarmupPluginConfig) and not session:
            raise ValueError("first-turn warmup requires a Session workload")
        if isinstance(
            self.warmup_config,
            (RequestCountWarmupPluginConfig, RequestRatioWarmupPluginConfig),
        ) and not independent:
            raise ValueError("request warmup requires an independent-request workload")
        if component_graph is None:
            trial_spec = TRIAL_PLANNERS.resolve(self.trial_config.kind)
            warmup_spec = WARMUP_PLANNERS.resolve(self.warmup_config.kind)
            bindings = (
                trial_spec.binding(
                    config=self.trial_config.model_dump(mode="json", exclude={"kind"}), order=0
                ),
                warmup_spec.binding(
                    config=self.warmup_config.model_dump(mode="json", exclude={"kind"}), order=1
                ),
            )
        else:
            bindings = tuple(
                component_graph.plugin(slot) for slot in ("trial-planner", "warmup-planner")
            )
        expected = (self.trial_config.kind, self.warmup_config.kind)
        if tuple(binding.name for binding in bindings) != expected:
            raise ValueError("ComponentGraph Trial/Warmup Planners do not match effective config")
        self.plugin_bindings = bindings
        self.trial_planner = bindings[0].factory(self.trial_config)
        self.warmup_planner = bindings[1].factory(self.warmup_config)
        TRIAL_PLANNERS.freeze()
        WARMUP_PLANNERS.freeze()

    def describe(self, *, run_id: str) -> tuple[TrialDescription, ...]:
        return self.trial_planner.plan(run_id, self.workload)

    def allocate(
        self,
        selection: SelectionRef,
        descriptions: tuple[TrialDescription, ...],
    ) -> TrialAssemblyPlan:
        warmups = tuple(self.warmup_planner.plan(trial) for trial in descriptions)
        allocator = SelectionAllocator(
            measured_count=(
                self.selection.measured_count
                if self.selection.measured_count_multiplier is None
                else None
            ),
            measured_count_multiplier=self.selection.measured_count_multiplier,
            measured_allocation=self.selection.measured_allocation,
        )
        allocation = allocator.allocate_selection(
            selection,
            tuple(
                TrialDescriptor(trial.trial_id, trial.concurrency) for trial in descriptions
            ),
            tuple(
                warmup_plan.demand(trial.trial_id)
                for trial, warmup_plan in zip(descriptions, warmups)
            ),
            input_condition=(
                descriptions[0].input_condition if descriptions else "none"
            ),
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
                )
                for trial, warmup_plan in zip(descriptions, warmups)
            ),
            allocation,
            self.plugin_bindings,
        )

    def required_units(
        self, descriptions: tuple[TrialDescription, ...]
    ) -> int | None:
        if self.selection.effective_measured_count == "all":
            return None
        result = SelectionAllocator(
            measured_count=self.selection.measured_count,
            measured_count_multiplier=self.selection.measured_count_multiplier,
            measured_allocation=self.selection.measured_allocation,
        ).allocate(
            tuple(TrialDescriptor(item.trial_id, item.concurrency) for item in descriptions),
            tuple(
                self.warmup_planner.plan(item).demand(item.trial_id)
                for item in descriptions
            ),
            eligible_count=2**63 - 1,
        )
        return result.warmup_reserved + result.measured_reserved

    def plan(self, selection: SelectionRef, *, run_id: str) -> TrialAssemblyPlan:
        return self.allocate(selection, self.describe(run_id=run_id))


class FixedSweepAssemblyService:
    def __init__(
        self,
        *,
        work_dir: str | Path,
        selection: SelectionConfigModel,
        workload: FixedConcurrencyConfig,
        trials: SweepTrialPlannerPluginConfig,
        warmup: WarmupPlannerPluginConfig | None = None,
        component_graph=None,
        trial_service: TrialAssemblyService | None = None,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.selection = selection
        self.trials = trial_service or TrialAssemblyService(
            selection=selection,
            workload=workload,
            trials=trials,
            warmup=warmup,
            component_graph=component_graph,
        )
        self.selection_bindings = (
            ()
            if component_graph is None
            else (
                *component_graph.plugins("selector"),
                component_graph.plugin("orderer"),
            )
        )

    def plan(self, prepared: PreparedDataset, *, run_id: str) -> FixedSweepAssemblyPlan:
        descriptions = self.trials.describe(run_id=run_id)
        grouped: dict[int | None, list[TrialDescription]] = {}
        for description in descriptions:
            grouped.setdefault(description.input_tokens, []).append(description)
        entries_by_id = {}
        for input_tokens, group in grouped.items():
            selection_config = self.selection
            if input_tokens is not None:
                selection_config = self.selection.model_copy(
                    update={
                        "selectors": (
                            InputTokenRangeSelectorPluginConfig(
                                minimum=input_tokens, maximum=input_tokens
                            ),
                            *self.selection.selectors,
                        )
                    }
                )
            suffix = "all" if input_tokens is None else f"input-{input_tokens}"
            selection_bindings = self.selection_bindings
            if selection_bindings and input_tokens is not None:
                dynamic = SELECTORS.binding(
                    "input-token-range",
                    config={"minimum": input_tokens, "maximum": input_tokens},
                )
                selection_bindings = (dynamic, *selection_bindings)
            selection_bindings = tuple(
                replace(binding, order=order)
                for order, binding in enumerate(selection_bindings)
            )
            selection = SelectionAssemblyService(
                self.work_dir / suffix,
                selection_config,
                bindings=selection_bindings or None,
                required_units=self.trials.required_units(tuple(group)),
            ).apply(prepared, run_id=f"{run_id}-{suffix}")
            allocated = self.trials.allocate(selection, tuple(group))
            entries_by_id.update(
                {
                    plan.trial_id: ExecutableTrialEntry(plan, selection)
                    for plan in allocated.trials
                }
            )
        return FixedSweepAssemblyPlan(
            tuple(entries_by_id[item.trial_id] for item in descriptions),
            self.trials.plugin_bindings,
        )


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
    )


class AdaptiveSweepAssemblyService:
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
        capacity_logic: CriteriaLogic = CriteriaLogic.ALL,
        trial_planner: SweepTrialPlannerPlugin | None = None,
        warmup_planner: WarmupPlannerSlot | None = None,
    ) -> None:
        budget = adaptive_sweep_budget(selection_config, trials, warmup, capacity_criteria)
        self.pool = AdaptiveSweepAllocationPool(
            budget=budget,
            measured_allocation=selection_config.measured_allocation,
            measured_count_multiplier=selection_config.measured_count_multiplier,
            warmup_count=getattr(warmup, "count", 0),
            warmup_ratio=getattr(warmup, "ratio", None),
            eligible_count=selection.manifest.selected_count,
        )
        self.selection = selection
        planner = trial_planner or SweepTrialPlannerPlugin(trials)
        self.search = planner.build_capacity_search(capacity_criteria, capacity_logic)
        self.workload = workload
        self.run_id = run_id
        warmup_planner = warmup_planner or WARMUP_PLANNERS.resolve(warmup.kind).factory(warmup)
        self.warmup = warmup_planner.plan(TrialDescription("adaptive-warmup", workload))
        self._trial_index = 0

    def next_plan(self) -> ExecutableTrialPlan | None:
        concurrency = self.search.next_concurrency()
        if concurrency is None:
            return None
        self._trial_index += 1
        trial_id = f"{self.run_id}-trial-{self._trial_index:04d}"
        claimed = self.pool.claim(trial_id, concurrency=concurrency)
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
        payload = {
            "pool_required": self.pool.budget.required_units,
            "warmup": [item.warmup.start, item.warmup.count, item.warmup_ids_hash],
            "measured": [item.measured.start, item.measured.count, item.measured_ids_hash],
        }
        allocation_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return ExecutableTrialPlan(
            trial_id,
            self.workload.model_copy(update={"concurrency": concurrency}),
            self.warmup,
            item,
            allocation_hash=allocation_hash,
        )

    def record(
        self,
        plan: ExecutableTrialPlan,
        *,
        capacity_passed: bool,
        sweep_guard_passed: bool = True,
        values: dict[str, float] | None = None,
    ) -> None:
        self.search.record(
            plan.workload.concurrency,
            TrialObservation(
                capacity_passed,
                sweep_guard_passed,
                values or {},
            ),
        )


class PreparedTrialRun:
    def __init__(
        self,
        *,
        entries: tuple[ExecutableTrialEntry, ...] = (),
        adaptive: AdaptiveSweepAssemblyService | None = None,
        plugin_bindings: tuple[PluginBinding, ...],
    ) -> None:
        self._adaptive = adaptive
        self._entries = iter(entries)
        self.plugin_bindings = plugin_bindings
        self.initial_plans = tuple(entry.plan for entry in entries)
        selections = (
            tuple(entry.selection for entry in entries)
            if self._adaptive is None
            else (self._adaptive.selection,)
        )
        self.selections = tuple(
            {selection.selection_id: selection for selection in selections}.values()
        )

    def next_entry(self) -> ExecutableTrialEntry | None:
        if self._adaptive is not None:
            plan = self._adaptive.next_plan()
            return None if plan is None else ExecutableTrialEntry(plan, self._adaptive.selection)
        return next(self._entries, None)

    def record(
        self,
        plan: ExecutableTrialPlan,
        summary,
    ) -> None:
        if self._adaptive is None:
            return
        self._adaptive.record(
            plan,
            capacity_passed=summary.capacity.passed,
            sweep_guard_passed=summary.sweep_guard.passed,
            values=trial_metric_values(summary),
        )

    @property
    def capacity_search(self) -> CapacitySearch | None:
        return None if self._adaptive is None else self._adaptive.search


def prepare_trial_run(
    prepared: PreparedDataset,
    *,
    run_id: str,
    work_dir: str | Path,
    selection: SelectionConfigModel,
    workload: SchedulingWorkload,
    trials: TrialPlannerPluginConfig,
    warmup: WarmupPlannerPluginConfig | None,
    capacity_criteria: tuple[TrialMetricCriterionConfig, ...],
    capacity_logic: CriteriaLogic,
    component_graph,
) -> PreparedTrialRun:
    warmup = resolve_warmup_config(workload, warmup)
    service = TrialAssemblyService(
        selection=selection,
        workload=workload,
        trials=trials,
        warmup=warmup,
        component_graph=component_graph,
    )
    if isinstance(trials, SweepTrialPlannerPluginConfig) and trials.mode is SweepMode.FIXED:
        fixed = FixedSweepAssemblyService(
            work_dir=work_dir,
            selection=selection,
            workload=workload,
            trials=trials,
            warmup=warmup,
            component_graph=component_graph,
            trial_service=service,
        ).plan(prepared, run_id=run_id)
        return PreparedTrialRun(entries=fixed.entries, plugin_bindings=fixed.plugin_bindings)
    if isinstance(trials, SweepTrialPlannerPluginConfig):
        required_units = adaptive_sweep_budget(
            selection, trials, warmup, capacity_criteria
        ).required_units
    else:
        required_units = service.required_units(service.describe(run_id=run_id))
    selected = SelectionAssemblyService(
        work_dir,
        selection,
        bindings=(*component_graph.plugins("selector"), component_graph.plugin("orderer")),
        required_units=required_units,
    ).apply(prepared, run_id=run_id)
    if isinstance(trials, SweepTrialPlannerPluginConfig):
        planner = service.trial_planner
        if not isinstance(planner, SweepTrialPlannerPlugin):
            raise TypeError("Sweep binding did not create SweepTrialPlannerPlugin")
        adaptive = AdaptiveSweepAssemblyService(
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
        return PreparedTrialRun(adaptive=adaptive, plugin_bindings=service.plugin_bindings)
    assembled = service.plan(selected, run_id=run_id)
    return PreparedTrialRun(
        entries=tuple(ExecutableTrialEntry(plan, selected) for plan in assembled.trials),
        plugin_bindings=assembled.plugin_bindings,
    )
