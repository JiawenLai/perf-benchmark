from __future__ import annotations

import asyncio
import bisect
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
    ContextMode,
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

    async def fetch_turn_async(self, turn_offset: int, ordinal: int) -> Turn:
        return await self._call(self._fetch_turn, turn_offset, ordinal)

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
                    self._close_resources,
                )
            )
        finally:
            await asyncio.shield(asyncio.to_thread(self._executor.shutdown, wait=True))

    def _close_resources(self) -> None:
        if self._connection is not None:
            self._connection.close()


class ParquetWorkloadFeed(WorkloadFeed):
    def __init__(self, workload: PreparedWorkload, plan: FeedPlan) -> None:
        super().__init__(plan)
        if not isinstance(workload, PreparedWorkload):
            raise TypeError("Workload Feed requires a Prepared Workload")
        self._workload = workload
        self._units = None
        self._turn_source = self._turn_reader = None
        workload_metadata = PreparedWorkloadArtifact.read_metadata(workload.store_uri)
        if workload_metadata.get("snapshot_id") != workload.snapshot_id:
            raise ValueError("Prepared Workload snapshot identity mismatch")
        if workload_metadata.get("selection_id") != workload.selection_id:
            raise ValueError("Prepared Workload selection identity mismatch")
        if workload_metadata.get("artifact_identity") != workload.artifact_identity:
            raise ValueError("Prepared Workload artifact identity does not match Selection")
        if workload_metadata.get("workload_view") != workload.workload_view.value:
            raise ValueError("Prepared Workload Workload View does not match Selection")
        if ContextMode(workload_metadata["context_mode"]) is not workload.context_mode:
            raise ValueError("Prepared Workload Context mode does not match Selection")
        if workload_metadata["turn_shape"] != workload.context_mode.turn_shape:
            raise ValueError("Prepared Workload Turn shape does not match Selection")
        if workload_metadata.get("sequence_ids_hash") != workload.sequence_ids_hash:
            raise ValueError("Prepared Workload Sequence identities do not match Selection")
        unit_count = int(workload_metadata["unit_count"])
        self._turn_count = int(workload_metadata["turn_count"])
        if plan.cycle_limit is None:
            if plan.rank_start > unit_count:
                raise ValueError("Feed Plan rank range starts outside Prepared Workload")
            if (
                plan.rank_count is not None
                and plan.rank_start + plan.rank_count > unit_count
            ):
                raise ValueError("Feed Plan rank range exceeds Prepared Workload")
        self._unit_count = unit_count
        self._next_rank = plan.rank_start
        self._rank_stop = (
            unit_count
            if plan.rank_count is None
            else plan.rank_start + plan.rank_count
        )
        self._virtual_stop = (
            None
            if plan.cycle_limit is None
            else plan.rank_start + plan.cycle_limit
        )
        self._done = (
            plan.rank_count == 0
            or plan.cycle_limit == 0
            or unit_count == 0
            or (plan.cycle_limit is None and plan.rank_start >= unit_count)
        )

    def _open(self) -> None:
        if self._units is not None:
            return
        import pyarrow as pa
        import pyarrow.ipc as ipc
        import pyarrow.parquet as pq

        root = Path(self._workload.store_uri)
        self._units = pq.ParquetFile(root / PreparedWorkloadArtifact.UNITS_NAME)
        self._turn_source = pa.memory_map(
            str(root / PreparedWorkloadArtifact.TURNS_NAME), "r"
        )
        self._turn_reader = ipc.open_file(self._turn_source)
        if self._units.schema_arrow != PreparedWorkloadArtifact.UNIT_SCHEMA:
            raise ValueError("Prepared Workload Unit schema mismatch")
        if self._turn_reader.schema != PreparedWorkloadArtifact.TURN_SCHEMA:
            raise ValueError("Prepared Workload Turn schema mismatch")
        if self._units.metadata.num_row_groups != self._unit_count:
            raise ValueError("Prepared Workload Unit offsets are incomplete")
        self._turn_batch_offsets = [0]
        for index in range(self._turn_reader.num_record_batches):
            self._turn_batch_offsets.append(
                self._turn_batch_offsets[-1] + self._turn_reader.get_batch(index).num_rows
            )
        if self._turn_batch_offsets[-1] != self._turn_count:
            raise ValueError("Prepared Workload Turn count mismatch")

    def _next_unit(self) -> WorkloadUnit | None:
        self._open()
        rank = self._next_selected_rank()
        if rank is None:
            self._done = True
            return None
        row = self._row_at_rank(rank)
        size = row["serialized_bytes"]
        if row["kind"] == "request":
            turn = self._fetch_turn(row["turn_offset"], 0)
            return ExecutionSequence(
                row["unit_id"],
                WorkloadView.REQUEST,
                request_projection_id=row["unit_id"],
                historical_started_at=ns_to_datetime(row["historical_start_ns"]),
                serialized_bytes=size,
                turn_offset=row["turn_offset"],
                turns=(turn,),
            )
        if row["kind"] == "session":
            return ExecutionSequence(
                row["unit_id"],
                WorkloadView.SESSION,
                turn_count=row["turn_count"],
                session_key=row["group_key"],
                user_key=row["user_key"],
                historical_started_at=ns_to_datetime(row["historical_start_ns"]),
                metadata=json.loads(row["metadata_json"] or "{}"),
                serialized_bytes=size,
                turn_offset=row["turn_offset"],
            )
        raise ValueError(f"unknown workload unit kind: {row['kind']!r}")

    def _next_selected_rank(self) -> int | None:
        if self.plan.cycle_limit is not None:
            if self._next_rank >= self._virtual_stop:
                return None
            rank = self._next_rank % self._unit_count
            self._next_rank += 1
            return rank
        if self._next_rank >= self._rank_stop:
            if not self.plan.cycle:
                return None
            self._next_rank = self.plan.rank_start
        rank = self._next_rank
        self._next_rank += 1
        return rank

    def _row_at_rank(self, target: int):
        row_group = self._units.metadata.row_group(target)
        field_index = self._units.schema_arrow.get_field_index("serialized_bytes")
        statistics = row_group.column(field_index).statistics
        if statistics is None or not statistics.has_min_max:
            raise ValueError("Prepared Workload Unit size statistics are missing")
        if int(statistics.max) > self.plan.max_bytes:
            raise MemoryError(
                "prepared unit exceeds the prefetch bound: "
                f"rank={target}, observed_mb={format_mb(int(statistics.max))}, "
                f"configured_mb={format_mb(self.plan.max_bytes)}"
            )
        table = self._units.read_row_group(target, use_threads=False)
        if table.num_rows != 1:
            raise ValueError("Prepared Workload Unit position is corrupt")
        row = {name: table.column(name)[0].as_py() for name in table.schema.names}
        if row["rank"] != target:
            raise ValueError("Prepared Workload rank space is incomplete")
        return row

    def _fetch_turn(self, turn_offset: int, ordinal: int) -> Turn:
        self._open()
        position = turn_offset + ordinal
        if turn_offset < 0 or ordinal < 0:
            raise KeyError(f"turn not found at position {position}")
        if position >= self._turn_batch_offsets[-1]:
            raise KeyError(f"turn not found at position {position}")
        batch_index = bisect.bisect_right(self._turn_batch_offsets, position) - 1
        batch = self._turn_reader.get_batch(batch_index)
        row_index = position - self._turn_batch_offsets[batch_index]
        row = {
            name: batch.column(name)[row_index].as_py()
            for name in batch.schema.names
        }
        if row["ordinal"] != ordinal:
            raise ValueError("Prepared Workload Turn order is corrupt")
        request = self._request_from_json(row["request_json"])
        if self.plan.max_output_tokens_override is not None:
            request = replace(request, max_output_tokens=self.plan.max_output_tokens_override)
        return Turn(row["turn_id"], row["ordinal"], request)

    def _close_resources(self) -> None:
        super()._close_resources()
        if self._units is not None:
            self._units.close()
            self._units = None
        if self._turn_source is not None:
            self._turn_source.close()
            self._turn_source = None
            self._turn_reader = None

    def _request_from_json(self, value: str):
        request_bytes = len(value.encode())
        if request_bytes >= self.plan.max_bytes:
            raise MemoryError("prepared Turn exceeds the feed byte bound")
        return request_from_json(
            value,
            load_media=True,
            media_max_bytes=self.plan.max_bytes - request_bytes,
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
