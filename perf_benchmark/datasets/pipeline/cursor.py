from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.core.models import (
    ConversationTraceRef,
    IndependentRequest,
    SelectionRef,
    Turn,
    WorkloadUnit,
)
from perf_benchmark.core.memory import BYTES_PER_MB, format_mb
from perf_benchmark.datasets.pipeline.serde import ns_to_datetime, request_from_json


@dataclass(frozen=True, slots=True)
class CursorDiagnostics:
    prefetch_units_high_water: int
    prefetch_mb_high_water: float
    feeder_wait_s: float


class WorkloadCursor:
    def __init__(
        self,
        selection: SelectionRef,
        *,
        rank_start: int = 0,
        rank_count: int | None = None,
        cycle: bool = False,
    ) -> None:
        if rank_start < 0 or (rank_count is not None and rank_count < 0):
            raise ValueError("cursor rank range must not be negative")
        self.selection = selection
        uri = f"file:{Path(selection.selection_store_uri).resolve()}?mode=ro"
        self.connection = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            "ATTACH DATABASE ? AS prepared",
            (f"file:{Path(selection.prepared_store_uri).resolve()}?mode=ro",),
        )
        self._query = """
            SELECT s.rank, u.*
            FROM selection_items s
            JOIN prepared.workload_units u ON u.unit_id = s.unit_id
            WHERE s.selection_id = ? AND s.rank >= ?
              AND (? IS NULL OR s.rank < ?)
            ORDER BY s.rank
        """
        self._params = (
            selection.selection_id,
            rank_start,
            rank_count,
            None if rank_count is None else rank_start + rank_count,
        )
        self._rows = self.connection.execute(self._query, self._params)
        available = max(0, selection.manifest.selected_count - rank_start)
        self._row_count = available if rank_count is None else min(available, rank_count)
        self._cycle = cycle
        self._pending: sqlite3.Row | None = None
        self._done = self._row_count == 0
        self._prefetch_units_high_water = 0
        self._prefetch_bytes_high_water = 0
        self._feeder_wait_ns = 0
        self._async_feeder_wait_ns = 0
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="dataset-feeder",
        )

    def fetch_units(self, max_units: int, max_bytes: int) -> list[WorkloadUnit]:
        if max_units <= 0 or max_bytes <= 0:
            raise ValueError("cursor limits must be positive")
        started_ns = time.perf_counter_ns()
        result: list[WorkloadUnit] = []
        used_bytes = 0
        while len(result) < max_units:
            row = self._pending or self._rows.fetchone()
            self._pending = None
            if row is None:
                if self._cycle and self._row_count:
                    self._rows = self.connection.execute(self._query, self._params)
                    row = self._rows.fetchone()
                if row is None:
                    self._done = True
                    break
            row_bytes = len((row["request_json"] or "").encode()) + len(
                (row["metadata_json"] or "").encode()
            )
            if row_bytes > max_bytes:
                raise MemoryError(
                    "prepared unit exceeds the prefetch bound: "
                    f"unit_id={row['unit_id']!r}, "
                    f"observed_mb={format_mb(row_bytes)}, configured_mb={format_mb(max_bytes)}"
                )
            if result and used_bytes + row_bytes > max_bytes:
                self._pending = row
                break
            result.append(_row_to_unit(row, row_bytes))
            used_bytes += row_bytes
        self._prefetch_units_high_water = max(self._prefetch_units_high_water, len(result))
        self._prefetch_bytes_high_water = max(self._prefetch_bytes_high_water, used_bytes)
        self._feeder_wait_ns += time.perf_counter_ns() - started_ns
        return result

    def fetch_turn(self, unit_id: str, ordinal: int) -> Turn:
        started_ns = time.perf_counter_ns()
        row = self.connection.execute(
            """
            SELECT * FROM prepared.workload_turns
            WHERE unit_id = ? AND ordinal = ?
            """,
            (unit_id, ordinal),
        ).fetchone()
        if row is None:
            raise KeyError(f"turn not found: {unit_id}/{ordinal}")
        turn = Turn(
            turn_id=row["turn_id"],
            ordinal=row["ordinal"],
            request=request_from_json(row["request_json"]),
        )
        self._feeder_wait_ns += time.perf_counter_ns() - started_ns
        return turn

    async def fetch_units_async(self, max_units: int, max_bytes: int) -> list[WorkloadUnit]:
        started_ns = time.perf_counter_ns()
        result = await asyncio.get_running_loop().run_in_executor(
            self._executor, self.fetch_units, max_units, max_bytes
        )
        self._async_feeder_wait_ns += time.perf_counter_ns() - started_ns
        return result

    async def fetch_turn_async(self, unit_id: str, ordinal: int) -> Turn:
        started_ns = time.perf_counter_ns()
        result = await asyncio.get_running_loop().run_in_executor(
            self._executor, self.fetch_turn, unit_id, ordinal
        )
        self._async_feeder_wait_ns += time.perf_counter_ns() - started_ns
        return result

    @property
    def diagnostics(self) -> CursorDiagnostics:
        return CursorDiagnostics(
            self._prefetch_units_high_water,
            self._prefetch_bytes_high_water / BYTES_PER_MB,
            (self._async_feeder_wait_ns or self._feeder_wait_ns) / 1e9,
        )

    def exhausted(self) -> bool:
        if self._cycle and self._row_count:
            return False
        return self._done and self._pending is None

    def close(self) -> None:
        self._executor.shutdown(wait=True)
        self.connection.close()

    def __enter__(self) -> "WorkloadCursor":
        return self

    def __exit__(self, *_args) -> None:
        self.close()


def _row_to_unit(row: sqlite3.Row, serialized_bytes: int) -> WorkloadUnit:
    if row["kind"] == "request":
        return IndependentRequest(
            unit_id=row["unit_id"],
            request=request_from_json(row["request_json"]),
            serialized_bytes=serialized_bytes,
        )
    if row["kind"] == "conversation":
        metadata = json.loads(row["metadata_json"] or "{}")
        return ConversationTraceRef(
            unit_id=row["unit_id"],
            session_key=row["group_key"],
            user_key=row["user_key"],
            turn_count=row["turn_count"],
            historical_started_at=ns_to_datetime(row["historical_start_ns"]),
            metadata=metadata,
            serialized_bytes=serialized_bytes,
        )
    raise ValueError(f"unknown workload unit kind: {row['kind']!r}")
