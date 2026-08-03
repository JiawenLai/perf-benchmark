from __future__ import annotations
from collections.abc import Iterable, Iterator
from perf_benchmark.core.models import MetricName
from perf_benchmark.core.runtime import RequestOutcome, RequestResult


FORMULA_VERSION = "5"


def workload_throughput_windows(
    rows: Iterable[tuple[int, int, int, int]],
    duration_ns: int,
    steady_bounds_ns: tuple[int, int] | None = None,
) -> dict[str, dict[str, float]]:
    if duration_ns <= 0:
        return {}
    wall_s = duration_ns / 1e9
    steady_start_s = steady_bounds_ns[0] / 1e9 if steady_bounds_ns is not None else None
    steady_end_s = steady_bounds_ns[1] / 1e9 if steady_bounds_ns is not None else None
    starts = (None, max(wall_s - 30.0, 0.0), wall_s * 0.2, steady_start_s)
    accumulators = [(0, 0, 0, 0) for _start in starts]

    # The projection supplies a completion-ordered cursor; each row is consumed once.
    for completed_ns, prompt_tokens, completion_tokens, cached_tokens in rows:
        completed_s = completed_ns / 1e9
        if completed_s <= 0:
            continue
        for index, (accumulator, start_s) in enumerate(zip(accumulators, starts)):
            in_window = start_s is None or completed_s > start_s
            if index == 3 and steady_end_s is not None:
                in_window = in_window and completed_s <= steady_end_s
            if in_window:
                accumulators[index] = tuple(
                    accumulated + value
                    for accumulated, value in zip(
                        accumulator, (1, prompt_tokens, completion_tokens, cached_tokens)
                    )
                )

    if not accumulators[0][0]:
        return {}

    def values(accumulator: tuple[int, int, int, int], span_s: float) -> dict[str, float]:
        count, prompt, output, cached = accumulator
        return {
            "rps": count / span_s if span_s > 0 else 0.0,
            "prompt": prompt / span_s if span_s > 0 else 0.0,
            "new_prompt": max(prompt - cached, 0) / span_s if span_s > 0 else 0.0,
            "cached_prompt": cached / span_s if span_s > 0 else 0.0,
            "completion": output / span_s if span_s > 0 else 0.0,
            "total": (prompt + output) / span_s if span_s > 0 else 0.0,
        }

    overall = values(accumulators[0], wall_s)

    def window(accumulator: tuple[int, int, int, int], start_s: float) -> dict[str, float]:
        span_s = wall_s - start_s
        return values(accumulator, span_s) if accumulator[0] and span_s > 0 else overall

    windows = {
        "overall": overall,
        "last30s": window(accumulators[1], starts[1]),
        "drop_first_20pct": window(accumulators[2], starts[2]),
    }
    if steady_start_s is not None and steady_end_s is not None:
        span_s = steady_end_s - steady_start_s
        if accumulators[3][0] and span_s > 0:
            windows["steady"] = values(accumulators[3], span_s)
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
