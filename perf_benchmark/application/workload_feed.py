from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from contextlib import suppress
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from perf_benchmark.core.memory import BYTES_PER_MB, format_mb
from perf_benchmark.core.errors import InputStarvationError
from perf_benchmark.core.models import (
    ExecutionSequence,
    FeedDiagnostics,
    FeedPlan,
    WorkloadView,
    PreparedWorkload,
    Turn,
    WorkloadUnit,
)
from perf_benchmark.datasets.preparation.serde import (
    ns_to_datetime,
    request_from_json,
    request_to_json,
)
from perf_benchmark.datasets.preparation.prepared_workload import PreparedWorkloadArtifact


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
        self._starvation_ns = self._starvation_count = 0
        self._queue = deque()
        self._queue_bytes = 0
        self._condition = asyncio.Condition()
        self._producer = None
        self._producer_error = None
        self._produced_units = self._produced_bytes = 0
        self._consumed_units = self._consumed_bytes = 0
        self._producer_started_ns = self._consumer_started_ns = 0
        self._primed = self._enforce_starvation = self._last_fetch_starved = False
        self._capacity_blocked = False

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
        self._ensure_producer()
        started = time.perf_counter_ns()
        async with self._condition:
            self._last_fetch_starved = not self._queue and not self._done
            if self._last_fetch_starved and self._enforce_starvation:
                self._starvation_count += 1
                raise InputStarvationError(
                    "Input Starvation: the prepared producer queue became empty during Trial execution"
                )
            await self._condition.wait_for(
                lambda: bool(self._queue)
                or self._producer_error is not None
                or self._done
                or self._closed
            )
            if self._producer_error is not None:
                raise self._producer_error
            if self._closed:
                raise RuntimeError("workload feed is closed")
            result, used = [], 0
            while self._queue and len(result) < max_units:
                unit = self._queue[0]
                size = unit.serialized_bytes or 0
                if result and used + size > max_bytes:
                    break
                if size > max_bytes:
                    if size > self.plan.max_bytes:
                        raise MemoryError(
                            "prepared unit exceeds the prefetch bound: "
                            f"unit_id={unit.unit_id!r}, observed_mb={format_mb(size)}, "
                            f"configured_mb={format_mb(self.plan.max_bytes)}"
                        )
                    break
                result.append(self._queue.popleft())
                self._queue_bytes -= size
                used += size
            self._condition.notify_all()
        if self._consumer_started_ns == 0:
            self._consumer_started_ns = started
        self._consumed_units += len(result)
        self._consumed_bytes += used
        self._wait_ns += time.perf_counter_ns() - started
        return result

    def _ensure_producer(self) -> None:
        if self._producer is None and not self._done:
            self._producer_started_ns = time.perf_counter_ns()
            self._producer = asyncio.create_task(
                self._produce(), name="prepared-workload-producer"
            )

    async def _produce(self) -> None:
        try:
            while not self._closed and not self._done:
                async with self._condition:
                    await self._condition.wait_for(
                        lambda: self._closed
                        or self._done
                        or (
                            len(self._queue) < self.plan.max_units
                            and self._queue_bytes < self.plan.max_bytes
                        )
                    )
                    if self._closed or self._done:
                        break
                    units = self.plan.max_units - len(self._queue)
                    available_bytes = self.plan.max_bytes - self._queue_bytes
                queue_bytes_before = self._queue_bytes
                produced = await self._call(self._fetch_units, units, available_bytes)
                async with self._condition:
                    if not produced:
                        self._capacity_blocked = bool(self._pending and self._queue)
                        self._condition.notify_all()
                        if not self._done and self._queue_bytes == queue_bytes_before:
                            await self._condition.wait_for(
                                lambda: self._closed
                                or self._done
                                or self._queue_bytes < queue_bytes_before
                            )
                        self._capacity_blocked = False
                        continue
                    self._capacity_blocked = False
                    produced_bytes = sum(item.serialized_bytes or 0 for item in produced)
                    self._queue.extend(produced)
                    self._queue_bytes += produced_bytes
                    self._produced_units += len(produced)
                    self._produced_bytes += produced_bytes
                    self._units_high_water = max(self._units_high_water, len(self._queue))
                    self._bytes_high_water = max(self._bytes_high_water, self._queue_bytes)
                    self._condition.notify_all()
        except asyncio.CancelledError:
            raise
        except BaseException as error:
            async with self._condition:
                self._producer_error = error
                self._done = True
                self._condition.notify_all()

    def record_starvation(self, duration_ns: int) -> None:
        if duration_ns <= 0 or not self._last_fetch_starved:
            return
        self._starvation_ns += duration_ns
        self._starvation_count += 1

    async def prime(self) -> None:
        self._ensure_producer()
        async with self._condition:
            await self._condition.wait_for(
                lambda: self._producer_error is not None
                or self._done
                or len(self._queue) >= self.plan.max_units
                or self._queue_bytes >= self.plan.max_bytes
                or self._capacity_blocked
            )
            if self._producer_error is not None:
                raise self._producer_error
        self._primed = True

    def enforce_no_starvation(self) -> None:
        if not self._primed:
            raise RuntimeError("workload feed must be primed before starvation enforcement")
        self._enforce_starvation = True

    def _fetch_units(self, max_units: int, max_bytes: int) -> list[WorkloadUnit]:
        result, used = [], 0
        while len(result) < max_units:
            unit, self._pending = self._pending or self._next_unit(), None
            if unit is None:
                break
            size = unit.serialized_bytes or 0
            if size > max_bytes:
                if size > self.plan.max_bytes:
                    raise MemoryError(
                        "prepared unit exceeds the prefetch bound: "
                        f"unit_id={unit.unit_id!r}, observed_mb={format_mb(size)}, "
                        f"configured_mb={format_mb(self.plan.max_bytes)}"
                    )
                self._pending = unit
                break
            if result and used + size > max_bytes:
                self._pending = unit
                break
            result.append(unit)
            used += size
        return result

    async def fetch_turn_async(self, unit_id: str, ordinal: int) -> Turn:
        return await self._call(self._fetch_turn, unit_id, ordinal)

    def exhausted(self) -> bool:
        return self._done and self._pending is None and not self._queue

    @property
    def diagnostics(self) -> FeedDiagnostics:
        now = time.perf_counter_ns()
        producer_s = max((now - self._producer_started_ns) / 1e9, 1e-12)
        consumer_s = max((now - self._consumer_started_ns) / 1e9, 1e-12)
        return FeedDiagnostics(
            self._units_high_water,
            self._bytes_high_water / BYTES_PER_MB,
            self._wait_ns / 1e9,
            self._starvation_ns / 1e9,
            self._starvation_count,
            self._produced_units / producer_s if self._producer_started_ns else 0.0,
            self._produced_bytes / producer_s if self._producer_started_ns else 0.0,
            self._consumed_units / consumer_s if self._consumer_started_ns else 0.0,
            self._consumed_bytes / consumer_s if self._consumer_started_ns else 0.0,
            len(self._queue),
            self._queue_bytes,
        )

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        async with self._condition:
            self._condition.notify_all()
        if self._producer is not None:
            self._producer.cancel()
            with suppress(asyncio.CancelledError):
                await self._producer
        try:
            await asyncio.shield(
                asyncio.get_running_loop().run_in_executor(
                    self._executor,
                    lambda: self._connection.close() if self._connection is not None else None,
                )
            )
        finally:
            await asyncio.shield(asyncio.to_thread(self._executor.shutdown, wait=True))


class ParquetWorkloadFeed(WorkloadFeed):
    def __init__(self, workload: PreparedWorkload, plan: FeedPlan) -> None:
        super().__init__(plan)
        if not isinstance(workload, PreparedWorkload):
            raise TypeError("Workload Feed requires a Prepared Workload")
        self._workload, self._rows = workload, None
        workload_metadata = PreparedWorkloadArtifact.validate(workload.store_uri)
        if workload_metadata.get("snapshot_id") != workload.snapshot_id:
            raise ValueError("Prepared Workload snapshot identity mismatch")
        if workload_metadata.get("selection_id") != workload.selection_id:
            raise ValueError("Prepared Workload selection identity mismatch")
        if workload_metadata.get("artifact_identity") != workload.artifact_identity:
            raise ValueError("Prepared Workload artifact identity does not match Selection")
        if (
            workload_metadata.get("selection_artifact_identity")
            != workload.selection_artifact_identity
        ):
            raise ValueError("Selection artifact identity does not match Prepared Workload")
        if workload_metadata.get("workload_view") != workload.workload_view.value:
            raise ValueError("Prepared Workload Workload View does not match Selection")
        if workload_metadata.get("sequence_ids_hash") != workload.sequence_ids_hash:
            raise ValueError("Prepared Workload Sequence identities do not match Selection")
        import pyarrow.parquet as pq

        unit_count = pq.ParquetFile(
            Path(workload.store_uri) / PreparedWorkloadArtifact.UNITS_NAME
        ).metadata.num_rows
        if plan.cycle_limit is None:
            if plan.rank_start > unit_count:
                raise ValueError("Feed Plan rank range starts outside Prepared Workload")
            if (
                plan.rank_count is not None
                and plan.rank_start + plan.rank_count > unit_count
            ):
                raise ValueError("Feed Plan rank range exceeds Prepared Workload")
        self._unit_count = unit_count
        self._done = (
            plan.rank_count == 0
            or plan.cycle_limit == 0
            or unit_count == 0
            or (plan.cycle_limit is None and plan.rank_start >= unit_count)
        )

    def _open(self) -> None:
        if self._connection is not None:
            return
        import duckdb

        self._connection = duckdb.connect()
        self._connection.execute("SET memory_limit='128MB'")
        self._connection.execute("SET threads=2")
        path = str(Path(self._workload.store_uri) / PreparedWorkloadArtifact.UNITS_NAME)
        if self.plan.cycle_limit is not None:
            selected_count = self._unit_count
            self._rows = self._connection.execute(
                "SELECT units.* FROM range(?, ?) AS occurrence(virtual_rank) "
                "JOIN read_parquet(?) AS units "
                "ON units.rank = occurrence.virtual_rank % ? ORDER BY occurrence.virtual_rank",
                (
                    self.plan.rank_start,
                    self.plan.rank_start + self.plan.cycle_limit,
                    path,
                    selected_count,
                ),
            ).to_arrow_reader(self.plan.max_units)
        else:
            self._rows = self._connection.execute(
                "SELECT * FROM read_parquet(?) "
                "WHERE rank >= ? AND (? IS NULL OR rank < ?) ORDER BY rank",
                (
                    path,
                    self.plan.rank_start,
                    self.plan.rank_count,
                    None
                    if self.plan.rank_count is None
                    else self.plan.rank_start + self.plan.rank_count,
                ),
            ).to_arrow_reader(self.plan.max_units)
        self._row_batch = None
        self._row_index = 0

    def _next_row(self):
        while self._row_batch is None or self._row_index >= self._row_batch.num_rows:
            self._row_batch = next(self._rows, None)
            self._row_index = 0
            if self._row_batch is None:
                return None
        batch, index = self._row_batch, self._row_index
        self._row_index += 1
        return {name: batch.column(name)[index].as_py() for name in batch.schema.names}

    def _next_unit(self) -> WorkloadUnit | None:
        self._open()
        row = self._next_row()
        if row is None and self.plan.cycle and self.plan.cycle_limit is None:
            self._rows = self._connection.execute(
                "SELECT * FROM read_parquet(?) "
                "WHERE rank >= ? AND (? IS NULL OR rank < ?) ORDER BY rank",
                (
                    str(Path(self._workload.store_uri) / PreparedWorkloadArtifact.UNITS_NAME),
                    self.plan.rank_start,
                    self.plan.rank_count,
                    None
                    if self.plan.rank_count is None
                    else self.plan.rank_start + self.plan.rank_count,
                ),
            ).to_arrow_reader(self.plan.max_units)
            row = self._next_row()
        if row is None:
            self._done = True
            return None
        size = len((row["request_json"] or "").encode()) + len(
            (row["metadata_json"] or "").encode()
        )
        if row["kind"] == "request":
            request = self._request_from_json(row["request_json"])
            size += _request_media_bytes(request)
            if self.plan.max_output_tokens_override is not None:
                request = replace(
                    request,
                    max_output_tokens=self.plan.max_output_tokens_override,
                )
            return ExecutionSequence(
                row["unit_id"],
                WorkloadView.REQUEST,
                request_projection_id=row["unit_id"],
                historical_started_at=ns_to_datetime(row["historical_start_ns"]),
                serialized_bytes=size,
                turns=(Turn(row["unit_id"], 0, request),),
            )
        if row["kind"] == "conversation":
            return ExecutionSequence(
                row["unit_id"],
                WorkloadView.SESSION,
                turn_count=row["turn_count"],
                session_key=row["group_key"],
                user_key=row["user_key"],
                historical_started_at=ns_to_datetime(row["historical_start_ns"]),
                metadata=json.loads(row["metadata_json"] or "{}"),
                serialized_bytes=size,
            )
        raise ValueError(f"unknown workload unit kind: {row['kind']!r}")

    def _fetch_turn(self, unit_id: str, ordinal: int) -> Turn:
        self._open()
        row = self._connection.execute(
            "SELECT * FROM read_parquet(?) WHERE unit_id = ? AND ordinal = ?",
            (
                str(Path(self._workload.store_uri) / PreparedWorkloadArtifact.TURNS_NAME),
                unit_id,
                ordinal,
            ),
        ).fetchone()
        if row is None:
            raise KeyError(f"turn not found: {unit_id}/{ordinal}")
        request = self._request_from_json(row[8])
        if self.plan.max_output_tokens_override is not None:
            request = replace(request, max_output_tokens=self.plan.max_output_tokens_override)
        return Turn(row[2], row[1], request)

    def _request_from_json(self, value: str):
        return request_from_json(
            value,
            load_media=True,
            media_max_bytes=self.plan.max_bytes,
        )


def _request_media_bytes(request) -> int:
    model_input = request.input
    if hasattr(model_input, "media"):
        return len(model_input.media.payload or b"")
    total = 0
    for message in getattr(model_input, "messages", ()):
        if isinstance(message.content, tuple):
            total += sum(len(getattr(part, "payload", None) or b"") for part in message.content)
    return total


def _turn_bytes(turn: Turn) -> int:
    return len(request_to_json(turn.request).encode()) + _request_media_bytes(turn.request)
