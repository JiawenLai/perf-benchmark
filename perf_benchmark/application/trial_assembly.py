from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Protocol

from perf_benchmark.application.selection_assembly import (
    SelectionAssemblyService,
    configured_selection_bindings,
)
from perf_benchmark.application.plugin_execution import reconstruct_plugin_config
from perf_benchmark.application.tuner import (
    CapacitySearchSnapshot,
    TrialObservation,
)
from perf_benchmark.config.models import (
    ClosedLoopTrialsConfig,
    DisabledWarmupPluginConfig as DisabledWarmupPluginConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FirstTurnWarmupPluginConfig,
    HistoricalReplayConfig,
    HistoricalTrialsConfig,
    OpenLoopTrialsConfig,
    RequestCountWarmupPluginConfig,
    RequestRatioWarmupPluginConfig,
    RequestRateConfig,
    SelectionConfigModel,
    SessionRequestRateConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
    TrialMetricCriterionConfig,
)
from perf_benchmark.core.models import (
    CriteriaLogic,
    ExhaustionPolicy,
    PreparedDataset,
    SelectionRef,
    TrialDataPolicy,
    WarmupKind,
)
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.datasets.pipeline.allocation import (
    AllocationResult,
    SelectionAllocator,
    TrialAllocation,
    TrialDescriptor,
    WarmupDemand,
)


IndependentWorkload = FixedConcurrencyConfig | RequestRateConfig | HistoricalReplayConfig
SessionWorkload = FixedActiveSessionsConfig | SessionRequestRateConfig
SchedulingWorkload = IndependentWorkload | SessionWorkload


def canonical_execution_workload(config) -> SchedulingWorkload:
    trials = config.trials
    if isinstance(trials, ClosedLoopTrialsConfig):
        return FixedConcurrencyConfig(
            concurrency=max(trials.concurrencies),
            duration_s=trials.max_duration_seconds,
            on_exhaustion=ExhaustionPolicy.STOP,
        )
    cap = trials.safety_cap if trials.safety_cap is not None else "unlimited"
    if isinstance(trials, OpenLoopTrialsConfig):
        return RequestRateConfig(
            request_rate=trials.request_rate,
            arrival=trials.arrival,
            burstiness=trials.burstiness,
            seed=config.seed,
            max_in_flight_requests=cap,
            duration_s=trials.max_duration_seconds,
        )
    if isinstance(trials, HistoricalTrialsConfig):
        return HistoricalReplayConfig(
            time_scale=trials.time_scale,
            max_in_flight_requests=cap,
            duration_s=trials.max_duration_seconds,
        )
    raise TypeError(f"unsupported canonical Trials config: {type(trials).__name__}")


def canonical_selection_config(config) -> SelectionConfigModel:
    demand = config.trials.measured_candidates_count
    return config.selection.model_copy(
        update={
            "measured_count": demand.count,
            "measured_count_multiplier": demand.multiplier,
            "measured_allocation": TrialDataPolicy.DISJOINT,
        }
    )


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
        return getattr(self.workload, "active_sessions", None)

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
for _trial_kind in ("closed-loop", "open-loop", "historical"):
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


class PreparedTrialRun:
    def __init__(
        self,
        *,
        entries: tuple[ExecutableTrialEntry, ...] = (),
        plugin_bindings: tuple[PluginBinding, ...],
        max_in_flight_requests: int | None = None,
    ) -> None:
        self._entries = iter(entries)
        self._issued: set[str] = set()
        self._recorded: set[str] = set()
        self._plugin_bindings = tuple(plugin_bindings)
        self._initial_plans = tuple(entry.plan for entry in entries)
        selections = tuple(entry.selection for entry in entries)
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

    @property
    def snapshot(self) -> PreparationSnapshot:
        return PreparationSnapshot(
            self._initial_plans,
            self._selections,
            self._plugin_bindings,
            self._max_in_flight_requests,
            None,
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
    seed: int = 2024,
) -> PreparedTrialRun:
    service = TrialAssemblyService(
        selection=selection,
        workload=workload,
        bindings=tuple(
            component_graph.plugin(slot) for slot in ("trial-planner", "warmup-planner")
        ),
    )
    max_in_flight_requests = _max_in_flight(workload)
    required_units = service.required_units(service.describe(run_id=run_id))
    selected = SelectionAssemblyService(
        work_dir,
        configured_selection_bindings(selection, seed=seed),
        required_units=required_units,
        minimum_turns=2 if getattr(workload, "skip_first_turn", False) else 1,
        protocol=protocol,
        protocol_capabilities=protocol_capabilities,
        seed=seed,
    ).apply(prepared, run_id=run_id)
    assembled = service.plan(selected, run_id=run_id)
    return PreparedTrialRun(
        entries=tuple(ExecutableTrialEntry(plan, selected) for plan in assembled.trials),
        plugin_bindings=assembled.plugin_bindings,
        max_in_flight_requests=max(
            (_max_in_flight(plan.workload) for plan in assembled.trials),
            default=max_in_flight_requests,
        ),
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
