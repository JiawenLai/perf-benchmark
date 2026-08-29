from __future__ import annotations

import asyncio
import logging
import time

from perf_benchmark.core.errors import SupplyCalibrationError
from perf_benchmark.core.models import FeedPlan, SupplyCalibration, WorkloadView
from perf_benchmark.application.observability.process_metrics import process_rss_high_water_bytes
from perf_benchmark.application.preparation.workload_feed import ParquetWorkloadFeed

_LOG = logging.getLogger(__name__)
_CLOSED_LOOP_BASELINE_ROWS_PER_S = 20_000.0
_SESSION_BASELINE_ROWS_PER_S = 5_000.0
_ROWS_PER_S_PER_SLOT = 1_000.0


async def calibrate_supply(
    selection,
    plan: FeedPlan,
    workload,
    *,
    measurement_s: float = 0.25,
    timeout_s: float = 10.0,
) -> SupplyCalibration:
    if measurement_s <= 0 or timeout_s <= 0 or measurement_s >= timeout_s:
        raise ValueError("supply calibration durations must be positive and bounded")
    available = max(0, selection.manifest.selected_count - plan.rank_start)
    selected = available if plan.rank_count is None else min(available, plan.rank_count)
    if plan.cycle_limit is not None:
        # Measure one prefetch window of the prepared pool. Cycling a large
        # selection must not require ingesting the entire corpus in one fetch.
        pool_count = selection.manifest.selected_count
        window = min(pool_count, plan.max_units)
        bounded_plan = FeedPlan(
            rank_start=0,
            rank_count=window,
            cycle=False,
            max_units=plan.max_units,
            max_bytes=plan.max_bytes,
            max_output_tokens_override=plan.max_output_tokens_override,
        )
        fully_prefetched = await _calibrate_fully_prefetched(
            selection.prepared_workload, bounded_plan, window, timeout_s
        )
        if fully_prefetched is not None:
            return fully_prefetched
    if not plan.cycle and 0 < selected <= plan.max_units:
        fully_prefetched = await _calibrate_fully_prefetched(
            selection.prepared_workload, plan, selected, timeout_s
        )
        if fully_prefetched is not None:
            return fully_prefetched
    feed = ParquetWorkloadFeed(
        selection.prepared_workload,
        FeedPlan(
            rank_start=0 if plan.cycle_limit is not None else plan.rank_start,
            rank_count=(
                selection.manifest.selected_count
                if plan.cycle_limit is not None
                else plan.rank_count
            ),
            cycle=True,
            max_units=plan.max_units,
            max_bytes=plan.max_bytes,
            max_output_tokens_override=plan.max_output_tokens_override,
        ),
    )
    started = time.perf_counter()
    rows = total_bytes = 0
    try:
        await asyncio.wait_for(feed.prime(), timeout=timeout_s)
        while time.perf_counter() - started < measurement_s:
            remaining = timeout_s - (time.perf_counter() - started)
            if remaining <= 0:
                raise asyncio.TimeoutError
            batch = await asyncio.wait_for(feed.fetch_units_async(), timeout=remaining)
            if not batch:
                break
            rows += sum(
                item.turn_count if item.workload_view is WorkloadView.SESSION else 1
                for item in batch
            )
            total_bytes += sum(item.serialized_bytes or 0 for item in batch)
    except asyncio.TimeoutError as error:
        raise SupplyCalibrationError(
            f"Data Supply Envelope calibration exceeded {timeout_s:g} seconds"
        ) from error
    finally:
        await feed.close()
    duration = max(time.perf_counter() - started, 1e-12)
    rows_per_s, bytes_per_s = rows / duration, total_bytes / duration
    average_bytes = total_bytes / max(rows, 1)
    expected_rows = _expected_rows_per_s(workload, average_bytes, rows)
    expected_bytes = expected_rows * average_bytes
    required_rows, required_bytes = expected_rows * 2, expected_bytes * 2
    row_headroom = rows_per_s / max(expected_rows, 1e-12)
    byte_headroom = bytes_per_s / max(expected_bytes, 1e-12)
    passed = rows > 0 and row_headroom >= 2 and byte_headroom >= 2
    reason = (
        "qualified"
        if passed
        else "empty selection"
        if rows == 0
        else "producer capacity is below the required 2x consumption headroom"
    )
    _LOG.debug(
        "supply_calibration_complete passed=%s reason=%s rows_per_s=%.0f required_rows=%.0f "
        "bytes_per_s=%.0f required_bytes=%.0f selected=%s",
        passed,
        reason,
        rows_per_s,
        required_rows,
        bytes_per_s,
        required_bytes,
        selected,
    )
    result = SupplyCalibration(
        duration,
        rows,
        total_bytes,
        rows_per_s,
        bytes_per_s,
        expected_rows,
        expected_bytes,
        required_rows,
        required_bytes,
        row_headroom,
        byte_headroom,
        process_rss_high_water_bytes(),
        passed,
        reason,
    )
    if not passed:
        error = SupplyCalibrationError(
            "Data Supply Envelope calibration failed: "
            f"rows={rows_per_s:.0f}/s required={required_rows:.0f}/s "
            f"(2× expected {expected_rows:.0f}/s), "
            f"bytes={bytes_per_s / (1024 * 1024):.1f} MiB/s "
            f"required={required_bytes / (1024 * 1024):.1f} MiB/s"
        )
        error.calibration = result
        raise error
    return result


async def _calibrate_fully_prefetched(workload, plan, selected: int, timeout_s: float):
    feed = ParquetWorkloadFeed(workload, plan)
    started = time.perf_counter()
    try:
        await asyncio.wait_for(feed.prime(), timeout=timeout_s)
        batch = await asyncio.wait_for(
            feed.fetch_units_async(selected, plan.max_bytes), timeout=timeout_s
        )
    finally:
        await feed.close()
    if len(batch) != selected:
        _LOG.debug(
            "supply_calibration_prefetch_incomplete selected=%s fetched=%s max_units=%s",
            selected,
            len(batch),
            plan.max_units,
        )
        return None
    duration = max(time.perf_counter() - started, 1e-12)
    rows = sum(
        item.turn_count if item.workload_view is WorkloadView.SESSION else 1
        for item in batch
    )
    total_bytes = sum(item.serialized_bytes or 0 for item in batch)
    _LOG.debug(
        "supply_calibration_fully_prefetched selected=%s rows=%s elapsed_s=%.3f",
        selected,
        rows,
        duration,
    )
    rows_per_s, bytes_per_s = rows / duration, total_bytes / duration
    return SupplyCalibration(
        duration,
        rows,
        total_bytes,
        rows_per_s,
        bytes_per_s,
        rows_per_s / 2,
        bytes_per_s / 2,
        rows_per_s,
        bytes_per_s,
        2.0,
        2.0,
        process_rss_high_water_bytes(),
        True,
        "fully-prefetched",
    )


def _expected_rows_per_s(workload, average_bytes: float, rows: int) -> float:
    """Guess how fast this load shape could consume feed rows if the target is instant.

    Open-loop uses ``request_rate``. Closed-loop / session use in-flight slots at
    1 ms per slot, capped at 20k (closed) or 5k (session). Large payloads lower
    the cap. Required supply is 2× this value; that 2× is not YAML-configurable.
    """

    configured = getattr(workload, "request_rate", None)
    if configured is not None:
        return float(configured)
    if rows and average_bytes >= 512 * 1024:
        return 100.0
    if average_bytes >= 32 * 1024:
        return 2_000.0
    session = "session" in str(getattr(workload, "kind", ""))
    baseline = _SESSION_BASELINE_ROWS_PER_S if session else _CLOSED_LOOP_BASELINE_ROWS_PER_S
    slots = getattr(workload, "concurrency", None)
    if slots is None:
        slots = getattr(workload, "active_sessions", None)
    if isinstance(slots, int) and slots > 0:
        return min(baseline, float(slots) * _ROWS_PER_S_PER_SLOT)
    return baseline
