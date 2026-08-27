from __future__ import annotations
from collections.abc import Iterable, Iterator, Mapping
import math
import numpy as np
from perf_benchmark.core.models import MetricName
from perf_benchmark.core.runtime import RequestOutcome, RequestResult


FORMULA_VERSION = "7"

WINDOW_STEADY_OCCUPANCY = "steady_occupancy"
WINDOW_STEADY_STRIP_10PCT = "steady_strip_10pct"
STEADY_STRIP_10PCT_INVALID = "steady_strip_10pct_invalid"

WINDOW_ORDER = (
    "overall",
    "last30s",
    "drop_first_20pct",
    WINDOW_STEADY_OCCUPANCY,
    WINDOW_STEADY_STRIP_10PCT,
)

WINDOW_LABELS: dict[str, str] = {
    "overall": "Overall",
    "last30s": "Last 30s",
    "drop_first_20pct": "Drop first 20%",
    WINDOW_STEADY_OCCUPANCY: "Steady occupancy",
    WINDOW_STEADY_STRIP_10PCT: "Steady strip 10%",
}


def discrete_distribution(values: Iterable[float]) -> dict[str, float | int | None]:
    array = (
        np.asarray(values, dtype=np.float64)
        if isinstance(values, (tuple, list, np.ndarray))
        else np.fromiter((float(value) for value in values), dtype=np.float64)
    )
    count = int(array.size)
    if count == 0:
        return {
            "n": 0, "am": None, "std": None, "tm": None,
            "p1": None, "p5": None, "p10": None, "p50": None,
            "p90": None, "p95": None, "p99": None,
            "min": None, "max": None,
        }
    trim = int(math.floor(count * 0.1))
    ordered = np.sort(array)
    retained = ordered[trim : count - trim] if trim else ordered
    percentiles = np.percentile(
        array,
        (1, 5, 10, 50, 90, 95, 99),
        method="inverted_cdf",
    )
    return {
        "n": count,
        "am": float(np.mean(array)),
        "std": float(np.std(array, ddof=1)) if count >= 2 else None,
        "tm": float(np.mean(retained)),
        "p1": float(percentiles[0]),
        "p5": float(percentiles[1]),
        "p10": float(percentiles[2]),
        "p50": float(percentiles[3]),
        "p90": float(percentiles[4]),
        "p95": float(percentiles[5]),
        "p99": float(percentiles[6]),
        "min": float(np.min(array)),
        "max": float(np.max(array)),
    }


def workload_throughput_windows(
    rows: Iterable[tuple[int, int, int | None, int | None, int | None]],
    bounds: Mapping[str, tuple[int, int] | None],
) -> dict[str, dict[str, float | None] | None]:
    accumulators = {
        window: {
            "count": 0,
            "prompt": 0,
            "completion": 0,
            "cached": 0,
            "missing_prompt": 0,
            "missing_completion": 0,
            "missing_cached": 0,
        }
        for window, window_bounds in bounds.items()
        if window_bounds is not None
    }

    # The projection supplies a completion-ordered cursor; each row is consumed once.
    for started_ns, completed_ns, prompt_tokens, completion_tokens, cached_tokens in rows:
        for window, window_bounds in bounds.items():
            if window_bounds is None:
                continue
            start_ns, end_ns = window_bounds
            if started_ns < start_ns or completed_ns > end_ns:
                continue
            accumulator = accumulators[window]
            accumulator["count"] += 1
            if prompt_tokens is None:
                accumulator["missing_prompt"] += 1
            else:
                accumulator["prompt"] += prompt_tokens
            if completion_tokens is None:
                accumulator["missing_completion"] += 1
            else:
                accumulator["completion"] += completion_tokens
            if cached_tokens is None:
                accumulator["missing_cached"] += 1
            else:
                accumulator["cached"] += cached_tokens

    def values(
        accumulator: Mapping[str, int], span_s: float
    ) -> dict[str, float | None] | None:
        count = accumulator["count"]
        if not count or span_s <= 0:
            return None
        prompt = accumulator["prompt"]
        completion = accumulator["completion"]
        cached = accumulator["cached"]
        prompt_observed = not accumulator["missing_prompt"]
        completion_observed = not accumulator["missing_completion"]
        cache_observed = prompt_observed and not accumulator["missing_cached"]
        return {
            "rps": count / span_s,
            "prompt": prompt / span_s if prompt_observed else None,
            "new_prompt": max(prompt - cached, 0) / span_s if cache_observed else None,
            "cached_prompt": cached / span_s if cache_observed else None,
            "completion": completion / span_s if completion_observed else None,
            "total": (
                (prompt + completion) / span_s
                if prompt_observed and completion_observed
                else None
            ),
        }

    return {
        window: values(accumulators[window], (window_bounds[1] - window_bounds[0]) / 1e9)
        for window, window_bounds in bounds.items()
        if window_bounds is not None
    }


def measurement_window_bounds(
    measured_bounds_ns: tuple[int, int],
    steady_occupancy_bounds_ns: tuple[int, int] | None,
) -> dict[str, tuple[int, int] | None]:
    start_ns, end_ns = measured_bounds_ns
    span_ns = max(0, end_ns - start_ns)
    last30_start = max(start_ns, end_ns - 30_000_000_000)
    drop_start = start_ns + int(span_ns * 0.2)
    windows: dict[str, tuple[int, int] | None] = {
        "overall": measured_bounds_ns if span_ns > 0 else None,
        "last30s": (last30_start, end_ns) if end_ns > last30_start else None,
        "drop_first_20pct": (drop_start, end_ns) if end_ns > drop_start else None,
        WINDOW_STEADY_OCCUPANCY: steady_occupancy_bounds_ns,
        WINDOW_STEADY_STRIP_10PCT: None,
    }
    if steady_occupancy_bounds_ns is not None:
        occupancy_start, occupancy_end = steady_occupancy_bounds_ns
        occupancy_span = max(0, occupancy_end - occupancy_start)
        strip_start = occupancy_start + int(occupancy_span * 0.1)
        strip_end = occupancy_end - int(occupancy_span * 0.1)
        if strip_end > strip_start:
            windows[WINDOW_STEADY_STRIP_10PCT] = (strip_start, strip_end)
    return windows


def persisted_metric_values(
    metric: MetricName,
    trial_id: str,
    *,
    itl_lists: bool = True,
    bounds_ns: tuple[int, int] | None = None,
) -> tuple[str, tuple[object, ...]]:
    if bounds_ns is not None and metric is MetricName.ITL_MS:
        return (
            "SELECT CAST(samples.value AS REAL) / 1000000 AS value "
            "FROM request_results requests, json_each(requests.itl_ns_json) samples "
            "WHERE requests.trial_id=? AND requests.phase != 'warmup' "
            "AND requests.outcome='success' AND requests.started_ns>=? "
            "AND requests.completed_ns<=?",
            (trial_id, *bounds_ns),
        )
    if bounds_ns is not None and (fact := _FACT_QUERIES.get(metric)):
        return (
            f"SELECT value FROM ({fact}) WHERE trial_id=? "
            "AND started_ns>=? AND completed_ns<=?",
            (trial_id, *bounds_ns),
        )
    if metric is MetricName.ITL_MS and itl_lists:
        return (
            "SELECT CAST(samples.value AS REAL) / 1000000 AS value "
            "FROM request_results requests, json_each(requests.itl_ns_json) samples "
            "WHERE requests.trial_id=? AND requests.phase != 'warmup' "
            "AND requests.outcome='success' "
            "UNION ALL SELECT value FROM metric_samples "
            "WHERE trial_id=? AND metric=? AND formula_version=?",
            (
                trial_id,
                trial_id,
                metric.value,
                FORMULA_VERSION,
            ),
        )
    fact = _FACT_QUERIES.get(metric)
    if fact:
        return (
            f"SELECT value FROM ({fact}) WHERE trial_id=? "
            "AND NOT EXISTS (SELECT 1 FROM metric_samples "
            "WHERE trial_id=? AND metric=? AND formula_version=?) "
            "UNION ALL SELECT value FROM metric_samples "
            "WHERE trial_id=? AND metric=? AND formula_version=?",
            (
                trial_id, trial_id, metric.value, FORMULA_VERSION,
                trial_id, metric.value, FORMULA_VERSION,
            ),
        )
    return (
        "SELECT value FROM metric_samples "
        "WHERE trial_id=? AND metric=? AND formula_version=?",
        (trial_id, metric.value, FORMULA_VERSION),
    )


_FACT_QUERIES = {
    MetricName.E2E_MS: "SELECT trial_id, started_ns, completed_ns, (completed_ns-started_ns)/1000000.0 AS value FROM request_results WHERE phase != 'warmup' AND outcome='success'",
    MetricName.TTFT_MS: "SELECT trial_id, started_ns, completed_ns, (first_output_ns-started_ns)/1000000.0 AS value FROM request_results WHERE phase != 'warmup' AND outcome='success' AND first_output_ns IS NOT NULL",
    MetricName.TPOT_MS: "SELECT trial_id, started_ns, completed_ns, (completed_ns-first_output_ns)/1000000.0/(completion_tokens-1) AS value FROM request_results WHERE phase != 'warmup' AND outcome='success' AND first_output_ns IS NOT NULL AND completion_tokens>1",
    MetricName.PREFILL_THROUGHPUT: "SELECT trial_id, started_ns, completed_ns, prompt_tokens/((first_output_ns-started_ns)/1000000000.0) AS value FROM request_results WHERE phase != 'warmup' AND outcome='success' AND prompt_tokens>0 AND first_output_ns IS NOT NULL AND first_output_ns>started_ns",
    MetricName.DECODE_THROUGHPUT: "SELECT trial_id, started_ns, completed_ns, (completion_tokens-1)/((completed_ns-first_output_ns)/1000000000.0) AS value FROM request_results WHERE phase != 'warmup' AND outcome='success' AND first_output_ns IS NOT NULL AND completion_tokens>1 AND completed_ns>first_output_ns",
    MetricName.SESSION_DURATION_MS: "SELECT trial_id, started_ns, completed_ns, (completed_ns-started_ns)/1000000.0 AS value FROM session_results WHERE phase != 'warmup' AND completed_ns IS NOT NULL",
}


def request_metric_samples(result: RequestResult) -> Iterator[tuple[MetricName, float]]:
    if result.outcome is not RequestOutcome.SUCCESS:
        return
    e2e_ns = result.completed_offset_ns - result.started_offset_ns
    yield MetricName.E2E_MS, e2e_ns / 1_000_000
    if result.first_output_offset_ns is None:
        return

    ttft_ns = result.first_output_offset_ns - result.started_offset_ns
    yield MetricName.TTFT_MS, ttft_ns / 1_000_000
    completion_tokens = result.completion_tokens or 0
    prompt_tokens = result.prompt_tokens or 0
    if prompt_tokens > 0 and ttft_ns > 0:
        yield MetricName.PREFILL_THROUGHPUT, prompt_tokens / (ttft_ns / 1e9)
    decode_ns = result.completed_offset_ns - result.first_output_offset_ns
    if completion_tokens > 1:
        yield MetricName.TPOT_MS, decode_ns / (completion_tokens - 1) / 1_000_000
    if completion_tokens > 1 and decode_ns > 0:
        yield MetricName.DECODE_THROUGHPUT, (completion_tokens - 1) / (decode_ns / 1e9)
    for previous, current in zip(result.token_offsets_ns, result.token_offsets_ns[1:]):
        yield MetricName.ITL_MS, (current - previous) / 1_000_000
