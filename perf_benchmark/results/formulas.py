from __future__ import annotations
from collections.abc import Iterator
from perf_benchmark.core.models import MetricName
from perf_benchmark.core.runtime import RequestOutcome, RequestResult


FORMULA_VERSION = "1"


def workload_throughput_windows(
    rows: list[tuple[int, int, int, int]], duration_ns: int
) -> dict[str, dict[str, float]]:
    """Return overall, last-30-second, and steady workload throughput views.

    ``rows`` contains successful requests as ``(completed_ns, prompt_tokens,
    completion_tokens, cached_tokens)``.  The calculation is kept here so
    renderers only format the canonical derived values.
    """
    if not rows or duration_ns <= 0:
        return {}
    ordered = sorted(rows)
    wall_s = duration_ns / 1e9

    def values(items: list[tuple[int, int, int, int]], span_s: float) -> dict[str, float]:
        prompt = sum(item[1] for item in items)
        output = sum(item[2] for item in items)
        cached = sum(item[3] for item in items)
        return {
            "rps": len(items) / span_s if span_s > 0 else 0.0,
            "prompt": prompt / span_s if span_s > 0 else 0.0,
            "new_prompt": max(prompt - cached, 0) / span_s if span_s > 0 else 0.0,
            "cached_prompt": cached / span_s if span_s > 0 else 0.0,
            "completion": output / span_s if span_s > 0 else 0.0,
            "total": (prompt + output) / span_s if span_s > 0 else 0.0,
        }

    overall = values(ordered, wall_s)

    def window(start_s: float) -> dict[str, float]:
        items = [row for row in ordered if row[0] / 1e9 > start_s]
        span_s = wall_s - start_s
        return values(items, span_s) if items and span_s > 0 else overall

    return {"overall": overall, "last30s": window(max(wall_s - 30.0, 0.0)), "steady": window(wall_s * 0.2)}


def persisted_metric_values(
    metric: MetricName, trial_id: str, *, itl_lists: bool = True
) -> tuple[str, tuple[object, ...]]:
    if metric is MetricName.ITL_MS and itl_lists:
        return (
            "SELECT CAST(samples.value AS REAL) / 1000000 AS value "
            "FROM request_results requests, json_each(requests.itl_ns_json) samples "
            "WHERE requests.trial_id=? AND requests.outcome='success' "
            "UNION ALL SELECT value FROM metric_samples WHERE trial_id=? AND metric=?",
            (trial_id, trial_id, metric.value),
        )
    fact = _FACT_QUERIES.get(metric)
    if fact:
        return (
            f"SELECT value FROM ({fact}) WHERE trial_id=? "
            "AND NOT EXISTS (SELECT 1 FROM metric_samples WHERE trial_id=? AND metric=?) "
            "UNION ALL SELECT value FROM metric_samples WHERE trial_id=? AND metric=?",
            (trial_id, trial_id, metric.value, trial_id, metric.value),
        )
    return (
        "SELECT value FROM metric_samples WHERE trial_id=? AND metric=?",
        (trial_id, metric.value),
    )


_FACT_QUERIES = {
    MetricName.E2E_MS: "SELECT trial_id, (completed_ns-started_ns)/1000000.0 AS value FROM request_results WHERE outcome='success'",
    MetricName.TTFT_MS: "SELECT trial_id, (first_output_ns-started_ns)/1000000.0 AS value FROM request_results WHERE outcome='success' AND first_output_ns IS NOT NULL",
    MetricName.TPOT_MS: "SELECT trial_id, (completed_ns-first_output_ns)/1000000.0/(completion_tokens-1) AS value FROM request_results WHERE outcome='success' AND first_output_ns IS NOT NULL AND completion_tokens>1",
    MetricName.PREFILL_THROUGHPUT: "SELECT trial_id, prompt_tokens/((first_output_ns-started_ns)/1000000000.0) AS value FROM request_results WHERE outcome='success' AND prompt_tokens>0 AND first_output_ns IS NOT NULL AND first_output_ns>started_ns",
    MetricName.DECODE_THROUGHPUT: "SELECT trial_id, (completion_tokens-1)/((completed_ns-first_output_ns)/1000000000.0) AS value FROM request_results WHERE outcome='success' AND first_output_ns IS NOT NULL AND completion_tokens>1 AND completed_ns>first_output_ns",
    MetricName.SESSION_DURATION_MS: "SELECT trial_id, (completed_ns-started_ns)/1000000.0 AS value FROM session_results WHERE completed_ns IS NOT NULL",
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
