from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

from perf_benchmark.core.memory import BYTES_PER_MB, format_mb
from perf_benchmark.core.models import (
    FeedDiagnostics,
    FeedPlan,
    SelectionRef,
    WorkloadUnit,
)
from perf_benchmark.datasets.pipeline.cursor import WorkloadCursor


class WorkloadFeed:
    def __init__(self, source, plan: FeedPlan) -> None:
        self._source, self.plan = source, plan
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prepared-feed")
        self._closed = False
        self._busy = False
        self._units_high_water = self._bytes_high_water = self._wait_ns = 0

    async def _call(self, method, *args):
        if self._closed:
            raise RuntimeError("workload feed is closed")
        if self._busy:
            raise RuntimeError("workload feed already has an active fetch")
        self._busy = True
        future = asyncio.get_running_loop().run_in_executor(self._executor, method, *args)
        future.add_done_callback(lambda _future: setattr(self, "_busy", False))
        return await asyncio.shield(future)

    async def fetch_units_async(
        self, requested_units: int | None = None, requested_bytes: int | None = None
    ) -> list[WorkloadUnit]:
        units = self.plan.max_units if requested_units is None else min(
            requested_units, self.plan.max_units
        )
        size = self.plan.max_bytes if requested_bytes is None else min(
            requested_bytes, self.plan.max_bytes
        )
        if min(units, size) <= 0:
            raise ValueError("requested feed limits must be positive")
        started = time.perf_counter_ns()
        result = await self._call(self._source.fetch_units, units, size)
        used = sum(unit.serialized_bytes or 0 for unit in result)
        self._units_high_water = max(self._units_high_water, len(result))
        self._bytes_high_water = max(self._bytes_high_water, used)
        self._wait_ns += time.perf_counter_ns() - started
        return result

    def exhausted(self) -> bool:
        return self._source.exhausted()

    @property
    def diagnostics(self) -> FeedDiagnostics:
        return FeedDiagnostics(
            self._units_high_water,
            self._bytes_high_water / BYTES_PER_MB,
            self._wait_ns / 1e9,
        )

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        future = asyncio.get_running_loop().run_in_executor(
            self._executor, self._source.close
        )
        try:
            await asyncio.shield(future)
        finally:
            self._executor.shutdown(wait=False)


class _MemorySource:
    def __init__(self, units: tuple[WorkloadUnit, ...], plan: FeedPlan) -> None:
        end = None if plan.rank_count is None else plan.rank_start + plan.rank_count
        self.units, self.cycle, self.position = units[plan.rank_start:end], plan.cycle, 0
        self.done = not self.units

    def fetch_units(self, max_units: int, max_bytes: int) -> list[WorkloadUnit]:
        result, used = [], 0
        while len(result) < max_units and self.units:
            if self.position == len(self.units):
                if not self.cycle:
                    self.done = True
                    break
                self.position = 0
            unit = self.units[self.position]
            size = unit.serialized_bytes or 0
            _check_size(unit.unit_id, size, max_bytes)
            if result and used + size > max_bytes:
                break
            result.append(unit)
            used += size
            self.position += 1
        return result

    def exhausted(self) -> bool:
        return self.done

    def close(self) -> None:
        pass


class InMemoryWorkloadFeed(WorkloadFeed):
    def __init__(self, units: tuple[WorkloadUnit, ...], plan: FeedPlan) -> None:
        super().__init__(_MemorySource(units, plan), plan)


class _SqliteSource:
    def __init__(self, selection: SelectionRef, plan: FeedPlan) -> None:
        self.selection, self.plan, self.cursor = selection, plan, None
        available = max(0, selection.manifest.selected_count - plan.rank_start)
        selected = available if plan.rank_count is None else min(available, plan.rank_count)
        self.empty = selected == 0

    def _open(self):
        if self.cursor is None:
            self.cursor = WorkloadCursor(
                self.selection,
                rank_start=self.plan.rank_start,
                rank_count=self.plan.rank_count,
                cycle=self.plan.cycle,
            )
        return self.cursor

    def fetch_units(self, max_units: int, max_bytes: int) -> list[WorkloadUnit]:
        return self._open().fetch_units(max_units, max_bytes)

    def exhausted(self) -> bool:
        return self.empty if self.cursor is None else self.cursor.exhausted()

    def close(self) -> None:
        if self.cursor is not None:
            self.cursor.close()


class SqliteWorkloadFeed(WorkloadFeed):
    def __init__(self, selection: SelectionRef, plan: FeedPlan) -> None:
        super().__init__(_SqliteSource(selection, plan), plan)


def _check_size(unit_id: str, observed: int, configured: int) -> None:
    if observed > configured:
        raise MemoryError(
            "prepared unit exceeds the prefetch bound: "
            f"unit_id={unit_id!r}, observed_mb={format_mb(observed)}, "
            f"configured_mb={format_mb(configured)}"
        )
