from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Literal

from perf_benchmark.core.adaptive_budget import ceil_fraction


MeasuredCount = int | Literal["all"]
MeasuredAllocation = Literal["reuse", "disjoint"]


@dataclass(frozen=True, slots=True)
class TrialDescriptor:
    # The small Trial description required by Selection allocation.

    trial_id: str
    concurrency: int | None = None
    minimum_measured: int = 0
    allocation_group: str | None = None
    reuse_group: str | None = None

    def __post_init__(self) -> None:
        for invalid, message in (
            (not self.trial_id, "trial_id must not be empty"),
            (self.concurrency is not None and self.concurrency <= 0, "trial concurrency must be positive"),
            (self.minimum_measured < 0, "trial minimum measured units must not be negative"),
            (self.allocation_group == "" or self.reuse_group == "", "trial allocation groups must not be empty"),
        ):
            if invalid:
                raise ValueError(message)


@dataclass(frozen=True, slots=True)
class WarmupDemand:
    trial_id: str
    count: int | None
    ratio: float | None = None

    def __post_init__(self) -> None:
        for invalid, message in (
            (not self.trial_id, "warmup trial_id must not be empty"),
            ((self.count is None) == (self.ratio is None), "warmup demand requires exactly one of count or ratio"),
            (self.count is not None and self.count < 0, "warmup count must not be negative"),
            (self.ratio is not None and not 0 < self.ratio <= 1, "warmup ratio must be in (0, 1]"),
        ):
            if invalid:
                raise ValueError(message)

    def count_for(self, measured_count: int) -> int:
        if measured_count < 0:
            raise ValueError("measured count must not be negative")
        if self.count is not None:
            return self.count
        return ceil_fraction(measured_count, Fraction(str(self.ratio)))


@dataclass(frozen=True, slots=True)
class RankRange:
    start: int
    count: int

    def __post_init__(self) -> None:
        if self.start < 0 or self.count < 0:
            raise ValueError("allocation rank range must not be negative")

    @property
    def stop(self) -> int:
        return self.start + self.count


@dataclass(frozen=True, slots=True)
class TrialAllocation:
    trial_id: str
    warmup: RankRange
    measured: RankRange
    warmup_ids_hash: str = ""
    measured_ids_hash: str = ""


@dataclass(frozen=True, slots=True)
class TrialDemand:
    """The complete demand submitted by fixed or adaptive planning."""

    trial_id: str
    point_id: str
    repetition: int
    concurrency: int
    warmup: WarmupDemand

    def __post_init__(self) -> None:
        if not self.trial_id or not self.point_id:
            raise ValueError("trial demand identifiers must not be empty")
        if self.repetition <= 0 or self.concurrency <= 0:
            raise ValueError("trial demand repetition and concurrency must be positive")


@dataclass(frozen=True, slots=True)
class AllocationResult:
    allocations: tuple[TrialAllocation, ...]
    eligible_count: int
    warmup_reserved: int
    measured_reserved: int
    allocation_hash: str = ""


@dataclass(frozen=True, slots=True)
class _Budget:
    measured: tuple[int, ...]
    warmup: tuple[int, ...]
    starts: tuple[int, ...]
    warmup_reserved: int
    measured_reserved: int

    @property
    def required(self) -> int:
        return self.warmup_reserved + self.measured_reserved


class _Shortfall(ValueError):
    def __init__(self, eligible: int, budget: _Budget) -> None:
        self.budget = budget
        super().__init__(
            "Selection allocation is insufficient: "
            f"eligible_count={eligible}, warmup_reserved={budget.warmup_reserved}, "
            f"measured_reserved={budget.measured_reserved}, required={budget.required}, "
            f"shortfall={budget.required - eligible}"
        )


def require_selection_capacity(
    *,
    eligible_count: int,
    warmup_reserved: int,
    measured_reserved: int,
    label: str = "Selection allocation",
) -> None:
    """Apply the canonical finite Selection shortfall rule."""

    required = warmup_reserved + measured_reserved
    if eligible_count < required:
        raise ValueError(
            f"{label} failed before network requests: eligible={eligible_count}; "
            f"warmup_reserved={warmup_reserved}; measured_reserved={measured_reserved}; "
            f"required={required}; shortfall={required - eligible_count}"
        )


class SelectionAllocator:
    # Allocate ordered Selection ranks without materializing workload units.

    def __init__(
        self,
        *,
        measured_count: MeasuredCount | None = None,
        measured_count_multiplier: int | None = None,
        measured_allocation: MeasuredAllocation = "disjoint",
    ) -> None:
        for invalid, message in (
            (measured_count is not None and measured_count_multiplier is not None,
             "trials.measured_candidates_count cannot define both an exact count and multiplier"),
            (measured_count not in {None, "all"} and measured_count <= 0,
             "trials.measured_candidates_count must be positive"),
            (measured_count_multiplier is not None and measured_count_multiplier <= 0,
             "trials.measured_candidates_count multiplier must be positive"),
            (measured_allocation not in {"reuse", "disjoint"},
             "trial allocation policy must be 'reuse' or 'disjoint'"),
        ):
            if invalid:
                raise ValueError(message)
        self.measured_count = measured_count
        self.measured_count_multiplier = measured_count_multiplier
        self.measured_allocation = measured_allocation

    def measured_units(self, trial: TrialDescriptor, eligible_count: int) -> int:
        if eligible_count < 0:
            raise ValueError("eligible_count must not be negative")
        if self.measured_count_multiplier is not None:
            if trial.concurrency is None:
                raise ValueError(
                    f"trial {trial.trial_id!r} requires concurrency for measured_count_multiplier"
                )
            return max(trial.concurrency * self.measured_count_multiplier, trial.minimum_measured)
        if self.measured_count_multiplier is None and (
            self.measured_count is None or self.measured_count == "all"
        ):
            return max(eligible_count, trial.minimum_measured)
        return self.measured_count

    def allocate(
        self,
        trials: Sequence[TrialDescriptor],
        warmups: Sequence[WarmupDemand],
        *,
        eligible_count: int,
    ) -> AllocationResult:
        if eligible_count < 0:
            raise ValueError("eligible_count must not be negative")
        if not trials:
            raise ValueError("at least one Trial is required")
        if len({trial.trial_id for trial in trials}) != len(trials):
            raise ValueError("Trial IDs must be unique")
        warmup_by_trial = {item.trial_id: item for item in warmups}
        if len(warmup_by_trial) != len(warmups):
            raise ValueError("warmup Trial IDs must be unique")
        unknown = set(warmup_by_trial).difference(trial.trial_id for trial in trials)
        if unknown:
            raise ValueError(f"warmup contains unknown Trial IDs: {sorted(unknown)!r}")

        if self.measured_count == "all" and len(trials) > 1 and self.measured_allocation == "disjoint":
            raise ValueError(
                "unbounded measured demand cannot use disjoint allocation for multiple Trials"
            )
        demands = tuple(warmup_by_trial.get(trial.trial_id) for trial in trials)
        if self.measured_count_multiplier is None and self.measured_count in {None, "all"}:
            measured = self._maximum_all_count(eligible_count, trials, demands)
            measured_counts = (max(measured, max(t.minimum_measured for t in trials)),) * len(trials)
        else:
            measured_counts = tuple(self.measured_units(trial, eligible_count) for trial in trials)
        for trial, measured_count in zip(trials, measured_counts):
            if measured_count < trial.minimum_measured:
                raise ValueError(
                    f"trials.measured_candidates_count={measured_count} is exact but Trial "
                    f"{trial.trial_id!r} requires at least {trial.minimum_measured} measured units"
                )
        warmup_counts = tuple(
            demand.count_for(count) if demand is not None else 0
            for count, demand in zip(measured_counts, demands)
        )
        measured_reserved, measured_starts = _layout(
            trials, measured_counts, self.measured_allocation
        )
        budget = _Budget(
            measured_counts, warmup_counts, measured_starts,
            sum(warmup_counts), measured_reserved,
        )
        if budget.required > eligible_count:
            raise _Shortfall(eligible_count, budget)

        warmup_cursor = 0
        allocations: list[TrialAllocation] = []
        for trial, measured_count, warmup_count, measured_start in zip(
            trials, budget.measured, budget.warmup, budget.starts
        ):
            warmup_range = RankRange(warmup_cursor, warmup_count)
            warmup_cursor = warmup_range.stop
            measured_range = RankRange(budget.warmup_reserved + measured_start, measured_count)
            allocations.append(TrialAllocation(trial.trial_id, warmup_range, measured_range))
        return AllocationResult(
            tuple(allocations), eligible_count, budget.warmup_reserved, budget.measured_reserved
        )

    def required_units(
        self, trials: Sequence[TrialDescriptor], warmups: Sequence[WarmupDemand]
    ) -> int | None:
        """Return the exact finite preparation demand without a fake eligible count."""

        if self.measured_count == "all" or (
            self.measured_count is None and self.measured_count_multiplier is None
        ):
            return None
        try:
            self.allocate(trials, warmups, eligible_count=0)
        except _Shortfall as error:
            return error.budget.required
        return 0

    def _maximum_all_count(
        self,
        eligible_count: int,
        trials: Sequence[TrialDescriptor],
        demands: Sequence[WarmupDemand | None],
    ) -> int:
        lower, upper = 0, eligible_count
        while lower < upper:
            candidate = (lower + upper + 1) // 2
            warmup_count = sum(
                demand.count_for(candidate) if demand is not None else 0
                for demand in demands
            )
            reserved, _ = _layout(trials, (candidate,) * len(trials), self.measured_allocation)
            if reserved + warmup_count <= eligible_count:
                lower = candidate
            else:
                upper = candidate - 1
        return lower

    def freeze(
        self, selection, result: AllocationResult, *, cycle: bool = False
    ) -> AllocationResult:
        # Attach deterministic unit-ID hashes by streaming allocated rank windows.

        if result.eligible_count != selection.manifest.selected_count:
            raise ValueError(
                "Selection allocation eligible count does not match the frozen Selection: "
                f"allocation={result.eligible_count}, selection={selection.manifest.selected_count}"
            )
        allocations = tuple(
            replace(
                item,
                warmup_ids_hash=(
                    selection.rank_hash(item.warmup.start, item.warmup.count, cycle=True)
                    if cycle
                    else selection.rank_hash(item.warmup.start, item.warmup.count)
                ),
                measured_ids_hash=(
                    selection.rank_hash(item.measured.start, item.measured.count, cycle=True)
                    if cycle
                    else selection.rank_hash(item.measured.start, item.measured.count)
                ),
            )
            for item in result.allocations
        )
        payload = {
            "snapshot_id": selection.snapshot_id,
            "selected_ids_hash": selection.manifest.selected_ids_hash,
            "eligible_count": result.eligible_count,
            "warmup_reserved": result.warmup_reserved,
            "measured_reserved": result.measured_reserved,
            "allocations": [
                {
                    "warmup": [item.warmup.start, item.warmup.count],
                    "measured": [item.measured.start, item.measured.count],
                    "warmup_ids_hash": item.warmup_ids_hash,
                    "measured_ids_hash": item.measured_ids_hash,
                }
                for item in allocations
            ],
        }
        allocation_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return replace(result, allocations=allocations, allocation_hash=allocation_hash)

    def allocate_selection(
        self,
        selection,
        trials: Sequence[TrialDescriptor],
        warmups: Sequence[WarmupDemand],
        *,
        input_condition: str = "none",
        on_exhaustion: Literal["cycle", "fail"] = "fail",
    ) -> AllocationResult:
        if on_exhaustion not in {"cycle", "fail"}:
            raise ValueError("allocation on_exhaustion must be 'cycle' or 'fail'")
        cycle = on_exhaustion == "cycle"
        try:
            result = self.allocate(
                trials,
                warmups,
                eligible_count=selection.manifest.selected_count,
            )
        except _Shortfall as error:
            if cycle and selection.manifest.selected_count > 0:
                # Allocate virtual ranks against the complete demand while
                # retaining the actual frozen Pool size in its identity.
                result = replace(
                    self.allocate(
                        trials,
                        warmups,
                        eligible_count=error.budget.required,
                    ),
                    eligible_count=selection.manifest.selected_count,
                )
            else:
                budget = error.budget
                requirements = [
                    f"{trial.trial_id}(warmup={warmup}, measured={measured})"
                    for trial, warmup, measured in zip(trials, budget.warmup, budget.measured)
                ]
                diagnostics = ", ".join(
                    f"{item['plugin']}:{item['before_count']}->{item['after_count']}"
                    for item in selection.manifest.policy_diagnostics
                ) or "none"
                eligible = selection.manifest.selected_count
                configured_target = max((trial.minimum_measured for trial in trials), default=0)
                raise ValueError(
                    "Selection allocation failed before network requests: "
                    f"input_condition={input_condition}; trials={'; '.join(requirements)}; "
                    f"selection_policy={diagnostics}; configured_target={configured_target}; "
                    f"eligible={eligible}; eligible_count={eligible}; "
                    f"warmup_reserved={budget.warmup_reserved}; "
                    f"measured_reserved={budget.measured_reserved}; required={budget.required}; "
                    f"shortfall={budget.required - eligible}. Increase source data, reduce "
                    "warmup count, or reduce trials.measured_candidates_count. "
                    f"Allocator detail: {error}"
                ) from error
        return self.freeze(selection, result, cycle=cycle)

    def open(
        self,
        selection,
        trials: Sequence[TrialDescriptor],
        warmups: Sequence[WarmupDemand],
        *,
        input_condition: str = "none",
        on_exhaustion: Literal["cycle", "fail"] = "fail",
    ) -> "_FixedTrialAllocationOwner":
        """Freeze fixed claims behind the same stateful claim contract."""

        result = self.allocate_selection(
            selection,
            trials,
            warmups,
            input_condition=input_condition,
            on_exhaustion=on_exhaustion,
        )
        return _FixedTrialAllocationOwner(result)


def _layout(
    trials: Sequence[TrialDescriptor], counts: Sequence[int], policy: MeasuredAllocation
) -> tuple[int, tuple[int, ...]]:
    groups: dict[str, list[int]] = {}
    for index, trial in enumerate(trials):
        groups.setdefault(trial.allocation_group or trial.reuse_group or trial.trial_id, []).append(index)
    starts, sizes = [0] * len(trials), []
    for indexes in groups.values():
        cursor, reused = 0, {}
        for index in indexes:
            key = trials[index].reuse_group
            if key is None:
                starts[index], cursor = cursor, cursor + counts[index]
            else:
                if key not in reused:
                    reused[key] = cursor
                    cursor += max(counts[item] for item in indexes if trials[item].reuse_group == key)
                starts[index] = reused[key]
        sizes.append(cursor)
    if policy == "reuse":
        return max(sizes, default=0), tuple(starts)
    base = 0
    for indexes, size in zip(groups.values(), sizes):
        for index in indexes:
            starts[index] += base
        base += size
    return base, tuple(starts)


class TrialAllocationOwner:
    """Own Pool cursor, grouping, exhaustion, rank ranges, and hashes."""

    @classmethod
    def open(cls, **kwargs) -> "TrialAllocationOwner":
        return cls(**kwargs)

    def __init__(
        self,
        *,
        selection,
        budget,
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

    def claim(self, demand: TrialDemand) -> TrialAllocation:
        measured_count = self._measured_units(demand.concurrency)
        warmup_count = demand.warmup.count_for(measured_count)
        warmup_key = self._group_key(demand.point_id, demand.repetition)
        warmup_group = self._warmup_groups.get(warmup_key)
        if warmup_group is None:
            reserve = (
                demand.warmup.count_for(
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
        key = self._group_key(demand.point_id, demand.repetition)
        group = self._groups.get(key)
        if group is None:
            start = self._measured_cursor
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
        allocation = TrialAllocation(demand.trial_id, warmup_range, measured_range)
        if self.on_exhaustion == "cycle":
            return replace(
                allocation,
                warmup_ids_hash=self.selection.rank_hash(
                    warmup_range.start, warmup_range.count, cycle=True
                ),
                measured_ids_hash=self.selection.rank_hash(
                    measured_range.start, measured_range.count, cycle=True
                ),
            )
        result = AllocationResult(
            (allocation,),
            self.selection.manifest.selected_count,
            self.budget.warmup_reserved,
            self.budget.measured_reserved,
        )
        return SelectionAllocator().freeze(self.selection, result).allocations[0]


class _FixedTrialAllocationOwner:
    def __init__(self, result: AllocationResult) -> None:
        self.result = result
        self._claims = {item.trial_id: item for item in result.allocations}
        self._issued: set[str] = set()

    def claim(self, demand: TrialDemand) -> TrialAllocation:
        if demand.trial_id in self._issued:
            raise ValueError(f"Trial was claimed more than once: {demand.trial_id}")
        try:
            allocation = self._claims[demand.trial_id]
        except KeyError as error:
            raise ValueError(f"unknown fixed Trial demand: {demand.trial_id}") from error
        self._issued.add(demand.trial_id)
        return allocation


__all__ = [
    "TrialAllocationOwner",
    "AllocationResult",
    "RankRange",
    "SelectionAllocator",
    "TrialAllocation",
    "TrialDescriptor",
    "TrialDemand",
    "WarmupDemand",
]
