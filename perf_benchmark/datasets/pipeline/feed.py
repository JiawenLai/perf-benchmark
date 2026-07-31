from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import cycle
from pathlib import Path

from perf_benchmark.core.memory import BYTES_PER_MB, format_mb
from perf_benchmark.core.models import (
    ConversationTraceRef,
    FeedDiagnostics,
    FeedPlan,
    IndependentRequest,
    SelectionRef,
    Turn,
    WorkloadUnit,
)
from perf_benchmark.datasets.pipeline.serde import ns_to_datetime, request_from_json

_UNIT_QUERY = """
    SELECT s.rank, u.* FROM selection_items s
    JOIN prepared.workload_units u ON u.unit_id = s.unit_id
    WHERE s.selection_id = ? AND s.rank >= ? AND (? IS NULL OR s.rank < ?)
    ORDER BY s.rank
"""


class WorkloadFeed:
    def __init__(self, plan: FeedPlan) -> None:
        self.plan, self._executor, self._connection, self._pending = (
            plan,
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="prepared-feed"),
            None,
            None,
        )
        self._closed = self._done = False
        self._units_high_water = self._bytes_high_water = self._wait_ns = 0

    async def _call(self, method, *args):
        if self._closed:
            raise RuntimeError("workload feed is closed")
        started = time.perf_counter_ns()
        try:
            return await asyncio.shield(
                asyncio.get_running_loop().run_in_executor(self._executor, method, *args)
            )
        finally:
            self._wait_ns += time.perf_counter_ns() - started

    async def fetch_units_async(
        self, requested_units: int | None = None, requested_bytes: int | None = None
    ) -> list[WorkloadUnit]:
        max_units = self.plan.max_units if requested_units is None else min(
            requested_units, self.plan.max_units
        )
        max_bytes = self.plan.max_bytes if requested_bytes is None else min(
            requested_bytes, self.plan.max_bytes
        )
        if min(max_units, max_bytes) <= 0:
            raise ValueError("requested feed limits must be positive")
        units = await self._call(self._fetch_units, max_units, max_bytes)
        self._units_high_water = max(self._units_high_water, len(units))
        self._bytes_high_water = max(
            self._bytes_high_water, sum(unit.serialized_bytes or 0 for unit in units)
        )
        return units

    def _fetch_units(self, max_units: int, max_bytes: int) -> list[WorkloadUnit]:
        result, used = [], 0
        while len(result) < max_units:
            unit, self._pending = self._pending or self._next_unit(), None
            if unit is None:
                break
            size = unit.serialized_bytes or 0
            if size > max_bytes:
                raise MemoryError(
                    "prepared unit exceeds the prefetch bound: "
                    f"unit_id={unit.unit_id!r}, observed_mb={format_mb(size)}, "
                    f"configured_mb={format_mb(max_bytes)}"
                )
            if result and used + size > max_bytes:
                self._pending = unit
                break
            result.append(unit)
            used += size
        return result

    async def fetch_turn_async(self, unit_id: str, ordinal: int) -> Turn:
        return await self._call(self._fetch_turn, unit_id, ordinal)

    def exhausted(self) -> bool:
        return self._done and self._pending is None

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
        try:
            await asyncio.shield(
                asyncio.get_running_loop().run_in_executor(
                    self._executor,
                    lambda: self._connection.close() if self._connection is not None else None,
                )
            )
        finally:
            await asyncio.shield(asyncio.to_thread(self._executor.shutdown, wait=True))

class InMemoryWorkloadFeed(WorkloadFeed):
    def __init__(
        self,
        units: tuple[WorkloadUnit, ...],
        plan: FeedPlan,
        *,
        turns: dict[tuple[str, int], Turn] | None = None,
    ) -> None:
        super().__init__(plan)
        selected = units[
            plan.rank_start : None
            if plan.rank_count is None
            else plan.rank_start + plan.rank_count
        ]
        self._iterator, self._turns = (
            iter(cycle(selected) if plan.cycle else selected),
            turns or {},
        )
        self._done = not selected

    def _next_unit(self) -> WorkloadUnit | None:
        unit = next(self._iterator, None)
        self._done = unit is None
        return unit

    def _fetch_turn(self, unit_id: str, ordinal: int) -> Turn:
        return self._turns[(unit_id, ordinal)]


class SqliteWorkloadFeed(WorkloadFeed):
    def __init__(self, selection: SelectionRef, plan: FeedPlan) -> None:
        super().__init__(plan)
        self._selection, self._rows = selection, None
        self._params = (
            selection.selection_id,
            plan.rank_start,
            plan.rank_count,
            None if plan.rank_count is None else plan.rank_start + plan.rank_count,
        )
        self._done = plan.rank_count == 0 or plan.rank_start >= selection.manifest.selected_count

    def _open(self) -> None:
        if self._connection is not None:
            return
        self._connection = sqlite3.connect(
            f"file:{Path(self._selection.selection_store_uri).resolve()}?mode=ro", uri=True
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute(
            "ATTACH DATABASE ? AS prepared",
            (f"file:{Path(self._selection.prepared_store_uri).resolve()}?mode=ro",),
        )
        self._rows = self._connection.execute(_UNIT_QUERY, self._params)

    def _next_unit(self) -> WorkloadUnit | None:
        self._open()
        row = self._rows.fetchone()
        if row is None and self.plan.cycle:
            self._rows = self._connection.execute(_UNIT_QUERY, self._params)
            row = self._rows.fetchone()
        if row is None:
            self._done = True
            return None
        size = len((row["request_json"] or "").encode()) + len(
            (row["metadata_json"] or "").encode()
        )
        if row["kind"] == "request":
            request = request_from_json(row["request_json"])
            if self.plan.max_output_tokens_override is not None:
                request = replace(
                    request,
                    max_output_tokens=self.plan.max_output_tokens_override,
                )
            return IndependentRequest(
                row["unit_id"], request, size
            )
        if row["kind"] == "conversation":
            return ConversationTraceRef(
                row["unit_id"],
                row["group_key"],
                row["user_key"],
                row["turn_count"],
                ns_to_datetime(row["historical_start_ns"]),
                json.loads(row["metadata_json"] or "{}"),
                size,
            )
        raise ValueError(f"unknown workload unit kind: {row['kind']!r}")

    def _fetch_turn(self, unit_id: str, ordinal: int) -> Turn:
        self._open()
        row = self._connection.execute(
            "SELECT * FROM prepared.workload_turns WHERE unit_id = ? AND ordinal = ?",
            (unit_id, ordinal),
        ).fetchone()
        if row is None:
            raise KeyError(f"turn not found: {unit_id}/{ordinal}")
        request = request_from_json(row["request_json"])
        if self.plan.max_output_tokens_override is not None:
            request = replace(request, max_output_tokens=self.plan.max_output_tokens_override)
        return Turn(row["turn_id"], row["ordinal"], request)
