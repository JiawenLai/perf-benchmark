"""Prefix-cache window reasons stay unavailable and do not invent a zero delta."""

from pathlib import Path

from perf_benchmark.integrations.prefix_cache_observation import (
    NOT_CONFIGURED,
    OVERALL_ONLY,
    SOURCE,
    ZERO_QUERIES,
    evaluate,
    finish_prefix_cache,
)
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION

_PUBLISHED_REASONS = (
    "measurement_window_unavailable",
    NOT_CONFIGURED,
    "prefix_cache_endpoint_missing",
    "prefix_cache_metrics_http_failed",
    "prefix_cache_parse_failed",
    "prefix_cache_baseline_missing",
    "prefix_cache_window_sample_missing",
    "prefix_cache_legacy_block_counters",
    "prefix_cache_series_mismatch",
    "prefix_cache_counter_reset",
    "prefix_cache_hits_without_queries",
    "prefix_cache_counters_missing",
    "prefix_cache_observation_failed",
    ZERO_QUERIES,
    OVERALL_ONLY,
)


def _exposition(queries, hits, family="vllm:prefix_cache"):
    return (
        f"# TYPE {family}_hits_total counter\n"
        f'{family}_hits_total{{engine="0"}} {hits}\n'
        f"# TYPE {family}_queries_total counter\n"
        f'{family}_queries_total{{engine="0"}} {queries}\n'
    )


def _backend(observation):
    backend = StandardMetricsBackend(
        {"steady": {"min_ratio": 0.95, "min_duration_s": 1.0}}, seed=0,
    )
    backend._prefix_cache = observation
    return backend


def test_measured_window_uses_library_keys_and_zero_queries_have_no_rate():
    observed = evaluate(
        [(10, _exposition(4, 1)), (30, _exposition(4, 1))], 20,
    )
    assert observed.reason is None
    assert (observed.query_tokens, observed.hit_tokens, observed.hit_rate) == (0.0, 0.0, None)
    points = {
        point.metric: point
        for point in _backend(observed)._prefix_cache_points("trial", "overall")
    }
    assert points["prefix_cache_query_tokens"].value == 0.0
    assert points["prefix_cache_query_tokens"].availability == "available"
    assert points["prefix_cache_query_tokens"].source == SOURCE
    rate = points["prefix_cache_hit_rate"]
    assert rate.availability == "unavailable"
    assert rate.unavailable_reason == ZERO_QUERIES
    assert rate.value is None
    assert rate.formula_version == FORMULA_VERSION


def test_counter_failures_stay_unavailable_without_a_zero_delta():
    cases = {
        "prefix_cache_baseline_missing": ([(20, _exposition(1, 0))], 10),
        "prefix_cache_window_sample_missing": ([(0, _exposition(1, 0))], 10),
        "prefix_cache_legacy_block_counters": (
            [(0, _exposition(1, 0, "vllm:gpu_prefix_cache")), (20, _exposition(2, 1, "vllm:gpu_prefix_cache"))],
            10,
        ),
        "prefix_cache_series_mismatch": (
            [(0, _exposition(1, 0)), (20, _exposition(2, 1) + 'vllm:prefix_cache_hits_total{engine="1"} 1\n'
             'vllm:prefix_cache_queries_total{engine="1"} 2\n')],
            10,
        ),
        "prefix_cache_counter_reset": (
            [(0, _exposition(5, 2)), (20, _exposition(4, 1))], 10,
        ),
    }
    for reason, (samples, start) in cases.items():
        observed = evaluate(samples, start)
        assert observed.reason == reason
        assert observed.query_tokens is None and observed.hit_tokens is None
        points = _backend(observed)._prefix_cache_points("trial", "overall")
        assert {point.availability for point in points} == {"unavailable"}
        assert {point.unavailable_reason for point in points} == {reason}
        assert {point.value for point in points} == {None}


def test_unconfigured_and_non_overall_windows_do_not_publish_a_delta():
    assert finish_prefix_cache("missing-trial", 10).reason == NOT_CONFIGURED
    points = _backend(None)._prefix_cache_points("trial", "last30s")
    assert {point.unavailable_reason for point in points} == {OVERALL_ONLY}
    assert {point.value for point in points} == {None}


def test_published_reasons_have_frontend_labels():
    text = Path(__file__).resolve().parents[2].joinpath("frontend/src/labels.ts").read_text(
        encoding="utf-8",
    )
    start = text.index("const reasons: Record<string, string> = {")
    block = text[start:text.index("};", start)]
    missing = [reason for reason in _PUBLISHED_REASONS if f"{reason}:" not in block]
    assert missing == []
