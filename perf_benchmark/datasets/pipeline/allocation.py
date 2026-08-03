"""Deterministic, disk-range allocation for warmup and measured Trial units."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal


MeasuredCount = int | Literal["all"]
MeasuredAllocation = Literal["reuse", "disjoint"]


@dataclass(frozen=True, slots=True)
class TrialDescriptor:
    """The small Trial description required by Selection allocation."""

    trial_id: str
    concurrency: int | None = None
    minimum_measured: int = 0
    allocation_group: str | None = None
    reuse_group: str | None = None

    def __post_init__(self) -> None:
        if not self.trial_id:
            raise ValueError("trial_id must not be empty")
        if self.concurrency is not None and self.concurrency <= 0:
            raise ValueError("trial concurrency must be positive")
        if self.minimum_measured < 0:
            raise ValueError("trial minimum measured units must not be negative")
        if self.allocation_group == "":
            raise ValueError("trial allocation_group must not be empty")
        if self.reuse_group == "":
            raise ValueError("trial reuse_group must not be empty")


@dataclass(frozen=True, slots=True)
class WarmupDemand:
    trial_id: str
    count: int | None
    ratio: float | None = None

    def __post_init__(self) -> None:
        if not self.trial_id:
            raise ValueError("warmup trial_id must not be empty")
        if (self.count is None) == (self.ratio is None):
            raise ValueError("warmup demand requires exactly one of count or ratio")
        if self.count is not None and self.count < 0:
            raise ValueError("warmup count must not be negative")
        if self.ratio is not None and not 0 < self.ratio <= 1:
            raise ValueError("warmup ratio must be in (0, 1]")

    def count_for(self, measured_count: int) -> int:
        if measured_count < 0:
            raise ValueError("measured count must not be negative")
        if self.count is not None:
            return self.count
        return math.ceil(measured_count * self.ratio)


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
class AllocationResult:
    allocations: tuple[TrialAllocation, ...]
    eligible_count: int
    warmup_reserved: int
    measured_reserved: int
    allocation_hash: str = ""


@dataclass(frozen=True, slots=True)
class _AllocationBudget:
    measured_counts: tuple[int, ...]
    warmup_counts: tuple[int, ...]
    measured_starts: tuple[int, ...]
    warmup_reserved: int
    measured_reserved: int

    @property
    def required(self) -> int:
        return self.warmup_reserved + self.measured_reserved


class _SelectionShortfall(ValueError):
    def __init__(self, eligible_count: int, budget: _AllocationBudget) -> None:
        self.budget = budget
        super().__init__(
            "Selection allocation is insufficient: "
            f"eligible_count={eligible_count}, warmup_reserved={budget.warmup_reserved}, "
            f"measured_reserved={budget.measured_reserved}, required={budget.required}, "
            f"shortfall={budget.required - eligible_count}"
        )


class SelectionAllocator:
    """Allocate ordered Selection ranks without materializing workload units.

    The allocator owns quantity calculation and cross-Trial reuse/disjoint semantics.
    Callers provide only compact Trial descriptors and warmup demands; the returned
    ranges can be handed directly to a disk-backed feed.
    """

    def __init__(
        self,
        *,
        measured_count: MeasuredCount | None = None,
        measured_count_multiplier: int | None = None,
        measured_allocation: MeasuredAllocation = "disjoint",
    ) -> None:
        if measured_count is not None and measured_count_multiplier is not None:
            raise ValueError(
                "selection.measured_count and selection.measured_count_multiplier are mutually exclusive"
            )
        if measured_count is not None and measured_count != "all" and measured_count <= 0:
            raise ValueError("selection.measured_count must be positive or 'all'")
        if measured_count_multiplier is not None and measured_count_multiplier <= 0:
            raise ValueError("selection.measured_count_multiplier must be positive")
        if measured_allocation not in {"reuse", "disjoint"}:
            raise ValueError("selection.measured_allocation must be 'reuse' or 'disjoint'")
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
            return max(
                trial.concurrency * self.measured_count_multiplier,
                trial.minimum_measured,
            )
        if self.measured_count_multiplier is None and (
            self.measured_count is None or self.measured_count == "all"
        ):
            return max(eligible_count, trial.minimum_measured)
        return max(self.measured_count, trial.minimum_measured)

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

        budget = self._budget(trials, warmup_by_trial, eligible_count)
        if budget.required > eligible_count:
            raise _SelectionShortfall(eligible_count, budget)

        warmup_cursor = 0
        allocations: list[TrialAllocation] = []
        for trial, measured_count, warmup_count, measured_start in zip(
            trials,
            budget.measured_counts,
            budget.warmup_counts,
            budget.measured_starts,
        ):
            warmup_range = RankRange(warmup_cursor, warmup_count)
            warmup_cursor = warmup_range.stop
            measured_range = RankRange(budget.warmup_reserved + measured_start, measured_count)
            allocations.append(TrialAllocation(trial.trial_id, warmup_range, measured_range))
        return AllocationResult(
            tuple(allocations),
            eligible_count,
            budget.warmup_reserved,
            budget.measured_reserved,
        )

    def _budget(
        self,
        trials: Sequence[TrialDescriptor],
        warmup_by_trial: dict[str, WarmupDemand],
        eligible_count: int,
    ) -> _AllocationBudget:
        if (
            self.measured_count == "all"
            and len(trials) > 1
            and self.measured_allocation == "disjoint"
        ):
            raise ValueError(
                "selection.measured_count='all' cannot use measured_allocation='disjoint' "
                "for multiple Trials"
            )
        if self.measured_count_multiplier is None and (
            self.measured_count is None or self.measured_count == "all"
        ):
            measured_count = self._maximum_all_count(
                eligible_count,
                trials,
                tuple(warmup_by_trial.get(trial.trial_id) for trial in trials),
            )
            measured_count = max(
                measured_count,
                max((trial.minimum_measured for trial in trials), default=0),
            )
            measured_counts = (measured_count,) * len(trials)
        else:
            measured_counts = tuple(
                self.measured_units(trial, eligible_count) for trial in trials
            )
        warmup_counts = tuple(
            demand.count_for(measured_count) if demand is not None else 0
            for trial, measured_count in zip(trials, measured_counts)
            for demand in (warmup_by_trial.get(trial.trial_id),)
        )
        warmup_reserved = sum(warmup_counts)
        measured_reserved, measured_starts = _measured_layout(
            trials, measured_counts, self.measured_allocation
        )
        return _AllocationBudget(
            measured_counts,
            warmup_counts,
            measured_starts,
            warmup_reserved,
            measured_reserved,
        )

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
            measured_reserved, _starts = _measured_layout(
                trials,
                (candidate,) * len(trials),
                self.measured_allocation,
            )
            if measured_reserved + warmup_count <= eligible_count:
                lower = candidate
            else:
                upper = candidate - 1
        return lower

    def freeze(self, selection, result: AllocationResult) -> AllocationResult:
        """Attach deterministic unit-ID hashes by streaming allocated rank windows."""

        if result.eligible_count != selection.manifest.selected_count:
            raise ValueError(
                "Selection allocation eligible count does not match the frozen Selection: "
                f"allocation={result.eligible_count}, selection={selection.manifest.selected_count}"
            )
        connection = sqlite3.connect(
            f"file:{selection.selection_store_uri}?mode=ro", uri=True
        )
        try:
            allocations = tuple(
                replace(
                    item,
                    warmup_ids_hash=_rank_hash(
                        connection, selection.selection_id, item.warmup
                    ),
                    measured_ids_hash=_rank_hash(
                        connection, selection.selection_id, item.measured
                    ),
                )
                for item in result.allocations
            )
        finally:
            connection.close()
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
    ) -> AllocationResult:
        try:
            result = self.allocate(
                trials,
                warmups,
                eligible_count=selection.manifest.selected_count,
            )
        except _SelectionShortfall as error:
            warmup_by_trial = {item.trial_id: item for item in warmups}
            budget = error.budget
            requirements = [
                f"{trial.trial_id}(warmup={warmup_count}, measured={measured_count})"
                for trial, warmup_count, measured_count in zip(
                    trials, budget.warmup_counts, budget.measured_counts
                )
            ]
            if set(warmup_by_trial).difference(trial.trial_id for trial in trials):
                raise
            total_required = budget.required
            diagnostics = ", ".join(
                f"{item['plugin']}:{item['before_count']}->{item['after_count']}"
                for item in selection.manifest.selector_diagnostics
            ) or "none"
            eligible = selection.manifest.selected_count
            shortfall = total_required - eligible
            configured_target = max(
                (trial.minimum_measured for trial in trials), default=0
            )
            raise ValueError(
                "Selection allocation failed before network requests: "
                f"input_condition={input_condition}; trials={'; '.join(requirements)}; "
                f"selectors={diagnostics}; configured_target={configured_target}; "
                f"eligible={eligible}; eligible_count={eligible}; "
                f"warmup_reserved={budget.warmup_reserved}; "
                f"measured_reserved={budget.measured_reserved}; required={total_required}; "
                f"shortfall={shortfall}. Increase Selector limits or source data, reduce "
                "warmup count, or reduce selection.measured_count. "
                f"Allocator detail: {error}"
            ) from error
        return self.freeze(selection, result)


def _measured_layout(
    trials: Sequence[TrialDescriptor],
    measured_counts: Sequence[int],
    policy: MeasuredAllocation,
) -> tuple[int, tuple[int, ...]]:
    allocation_groups: dict[tuple[str, str], list[int]] = {}
    for index, trial in enumerate(trials):
        group = trial.allocation_group or trial.reuse_group or trial.trial_id
        allocation_groups.setdefault(("allocation", group), []).append(index)

    starts = [0] * len(trials)
    group_sizes: list[int] = []
    for indexes in allocation_groups.values():
        reuse_sizes: dict[str, int] = {}
        for index in indexes:
            reuse_group = trials[index].reuse_group
            if reuse_group is not None:
                reuse_sizes[reuse_group] = max(
                    reuse_sizes.get(reuse_group, 0), measured_counts[index]
                )
        cursor = 0
        reuse_starts: dict[str, int] = {}
        for index in indexes:
            reuse_group = trials[index].reuse_group
            if reuse_group is None:
                starts[index] = cursor
                cursor += measured_counts[index]
            else:
                if reuse_group not in reuse_starts:
                    reuse_starts[reuse_group] = cursor
                    cursor += reuse_sizes[reuse_group]
                starts[index] = reuse_starts[reuse_group]
        group_sizes.append(cursor)

    if policy == "reuse":
        return max(group_sizes, default=0), tuple(starts)
    group_base = 0
    for indexes, group_size in zip(allocation_groups.values(), group_sizes):
        for index in indexes:
            starts[index] += group_base
        group_base += group_size
    return group_base, tuple(starts)


def _rank_hash(
    connection: sqlite3.Connection, selection_id: str, rank_range: RankRange
) -> str:
    digest = hashlib.sha256()
    count = 0
    rows = connection.execute(
        "SELECT unit_id FROM selection_items WHERE selection_id = ? "
        "AND rank >= ? AND rank < ? ORDER BY rank",
        (selection_id, rank_range.start, rank_range.stop),
    )
    for (unit_id,) in rows:
        digest.update(unit_id.encode())
        digest.update(b"\0")
        count += 1
    if count != rank_range.count:
        raise ValueError(
            f"allocation rank range [{rank_range.start}, {rank_range.stop}) expected "
            f"{rank_range.count} unit(s), found {count}"
        )
    return digest.hexdigest()
