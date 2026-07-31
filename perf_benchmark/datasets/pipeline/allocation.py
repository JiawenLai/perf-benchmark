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

    def __post_init__(self) -> None:
        if not self.trial_id:
            raise ValueError("trial_id must not be empty")
        if self.concurrency is not None and self.concurrency <= 0:
            raise ValueError("trial concurrency must be positive")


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
            return trial.concurrency * self.measured_count_multiplier
        if self.measured_count_multiplier is None and (
            self.measured_count is None or self.measured_count == "all"
        ):
            return eligible_count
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
                "selection.measured_count='all' cannot use measured_allocation='disjoint' for multiple Trials"
            )
        if self.measured_count_multiplier is None and (
            self.measured_count is None or self.measured_count == "all"
        ):
            measured_count = self._maximum_all_count(
                eligible_count,
                tuple(warmup_by_trial.get(trial.trial_id) for trial in trials),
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
        measured_reserved = (
            max(measured_counts)
            if self.measured_allocation == "reuse"
            else sum(measured_counts)
        )
        required = warmup_reserved + measured_reserved
        if required > eligible_count:
            raise ValueError(
                "Selection allocation is insufficient: "
                f"eligible_count={eligible_count}, warmup_reserved={warmup_reserved}, "
                f"measured_reserved={measured_reserved}, required={required}, "
                f"shortfall={required - eligible_count}"
            )

        warmup_cursor = 0
        measured_cursor = warmup_reserved
        allocations: list[TrialAllocation] = []
        for trial, measured_count, warmup_count in zip(
            trials, measured_counts, warmup_counts
        ):
            warmup_range = RankRange(warmup_cursor, warmup_count)
            warmup_cursor = warmup_range.stop
            if self.measured_allocation == "reuse":
                measured_range = RankRange(warmup_reserved, measured_count)
            else:
                measured_range = RankRange(measured_cursor, measured_count)
                measured_cursor = measured_range.stop
            allocations.append(TrialAllocation(trial.trial_id, warmup_range, measured_range))
        return AllocationResult(
            tuple(allocations), eligible_count, warmup_reserved, measured_reserved
        )

    @staticmethod
    def _maximum_all_count(
        eligible_count: int, demands: Sequence[WarmupDemand | None]
    ) -> int:
        lower, upper = 0, eligible_count
        while lower < upper:
            candidate = (lower + upper + 1) // 2
            warmup_count = sum(
                demand.count_for(candidate) if demand is not None else 0
                for demand in demands
            )
            if candidate + warmup_count <= eligible_count:
                lower = candidate
            else:
                upper = candidate - 1
        warmup_count = sum(
            demand.count_for(lower) if demand is not None else 0 for demand in demands
        )
        if warmup_count > eligible_count:
            raise ValueError(
                "Selection allocation is insufficient: "
                f"eligible_count={eligible_count}, warmup_reserved={warmup_count}, "
                "measured_reserved=0, "
                f"required={warmup_count}, shortfall={warmup_count - eligible_count}"
            )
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
        except ValueError as error:
            warmup_by_trial = {item.trial_id: item for item in warmups}
            requirements = []
            warmup_reserved = sum(
                (
                    demand.count
                    if demand is not None and demand.count is not None
                    else 0
                )
                for trial in trials
                for demand in (warmup_by_trial.get(trial.trial_id),)
            )
            available_measured = max(
                0, selection.manifest.selected_count - warmup_reserved
            )
            measured_counts = []
            for trial in trials:
                demand = warmup_by_trial.get(trial.trial_id)
                measured_count = self.measured_units(trial, available_measured)
                warmup_count = demand.count_for(measured_count) if demand is not None else 0
                measured_counts.append(measured_count)
                requirements.append(
                    f"{trial.trial_id}(warmup={warmup_count}, measured={measured_count})"
                )
            measured_reserved = (
                max(measured_counts, default=0)
                if self.measured_allocation == "reuse"
                else sum(measured_counts)
            )
            total_required = warmup_reserved + measured_reserved
            diagnostics = ", ".join(
                f"{item['plugin']}:{item['before_count']}->{item['after_count']}"
                for item in selection.manifest.selector_diagnostics
            ) or "none"
            eligible = selection.manifest.selected_count
            shortfall = max(0, total_required - eligible)
            raise ValueError(
                "Selection allocation failed before network requests: "
                f"input_condition={input_condition}; trials={'; '.join(requirements)}; "
                f"selectors={diagnostics}; eligible={eligible}; required={total_required}; "
                f"shortfall={shortfall}. Increase Selector limits or source data, reduce "
                "warmup count, or reduce selection.measured_count. "
                f"Allocator detail: {error}"
            ) from error
        return self.freeze(selection, result)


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
