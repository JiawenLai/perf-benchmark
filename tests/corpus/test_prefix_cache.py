import pytest
from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest

from perf_benchmark.corpus.prefix_cache import (
    prefix_cache_counter_delta,
    prefix_cache_counter_window,
)


def _snapshot(engine0_hits, engine0_queries, engine1_hits, engine1_queries, family="vllm:prefix_cache"):
    return "\n".join([
        "# HELP prefix cache",
        "# TYPE ignored counter",
        f'{family}_hits_total{{engine="0",model="m"}} {engine0_hits}',
        f'{family}_queries_total{{engine="0",model="m"}} {engine0_queries}',
        f'{family}_hits_total{{engine="1",model="m"}} {engine1_hits}',
        f'{family}_queries_total{{engine="1",model="m"}} {engine1_queries} 1710000000000',
        'other_metric{engine="0"} 5',
        "",
    ])


def test_prefix_cache_counter_delta_subtracts_one_family_per_engine():
    baseline = _snapshot(10, 40, 0, 20)
    after = _snapshot(40, 100, 10, 50)
    delta = prefix_cache_counter_delta(baseline, after)
    assert delta["hit_tokens"] == 40
    assert delta["query_tokens"] == 90
    assert delta["hit_rate"] == 40 / 90
    assert delta["engines"]["0"] == {"hit_tokens": 30, "query_tokens": 60, "hit_rate": 0.5}
    assert delta["engines"]["1"]["hit_tokens"] == 10
    assert delta["engines"]["1"]["query_tokens"] == 30


def test_prefix_cache_counter_delta_rejects_inconsistent_snapshots():
    baseline = _snapshot(0, 0, 0, 0)
    decreased = _snapshot(0, 10, 0, 10)
    with pytest.raises(ValueError, match="decreased"):
        prefix_cache_counter_delta(_snapshot(5, 10, 0, 10), decreased)
    with pytest.raises(ValueError, match="count blocks, not tokens"):
        prefix_cache_counter_delta(baseline, _snapshot(1, 2, 3, 4, family="vllm:gpu_prefix_cache"))
    with pytest.raises(ValueError, match="no vLLM"):
        prefix_cache_counter_delta("# only comments\n", "# only comments\nup 1\n")
    with pytest.raises(ValueError, match="different"):
        prefix_cache_counter_delta(
            'vllm:prefix_cache_hits_total{engine="0"} 0\nvllm:prefix_cache_queries_total{engine="0"} 0\n',
            'vllm:prefix_cache_hits_total{engine="0"} 1\nvllm:prefix_cache_queries_total{engine="1"} 1\n'
            'vllm:prefix_cache_queries_total{engine="0"} 2\nvllm:prefix_cache_hits_total{engine="1"} 0\n',
        )
    with pytest.raises(ValueError, match="without queries"):
        prefix_cache_counter_delta(
            'vllm:prefix_cache_hits_total 0\nvllm:prefix_cache_queries_total 4\n',
            'vllm:prefix_cache_hits_total 2\nvllm:prefix_cache_queries_total 4\n',
        )


def test_prefix_cache_counter_delta_reports_an_empty_window():
    text = 'vllm:prefix_cache_hits_total 8\nvllm:prefix_cache_queries_total 8\n'
    delta = prefix_cache_counter_delta(text, text)
    assert delta["hit_rate"] is None
    assert delta["engines"][""]["hit_tokens"] == 0
    assert delta["query_tokens"] == 0


@pytest.mark.parametrize("model_name", ["plain-model", 'model{a}\\revision\n"test"'])
def test_prefix_cache_counter_delta_accepts_exported_labels(model_name):
    def snapshot(hits, queries):
        registry = CollectorRegistry()
        for role, value in (("hits", hits), ("queries", queries)):
            Counter(f"vllm:prefix_cache_{role}", "Prefix cache tokens", ["engine", "model_name"],
                    registry=registry).labels("0", model_name).inc(value)
        Gauge("runtime_info", "Unrelated runtime configuration", ["configuration"],
              registry=registry).labels('{"cache": true}').set(1)
        return generate_latest(registry).decode("utf-8")

    delta = prefix_cache_counter_delta(snapshot(4, 10), snapshot(10, 30))

    assert delta["engines"]["0"] == {"hit_tokens": 6, "query_tokens": 20, "hit_rate": 0.3}
    assert delta["hit_rate"] == 0.3


@pytest.mark.parametrize("suffix", ["", "_total"])
@pytest.mark.parametrize("include_token_counters", [False, True])
def test_prefix_cache_counter_delta_rejects_block_counters(suffix, include_token_counters):
    baseline = _snapshot(1, 2, 3, 4, family="vllm:gpu_prefix_cache").replace("_total", suffix)
    after = _snapshot(5, 10, 3, 8, family="vllm:gpu_prefix_cache").replace("_total", suffix)
    if include_token_counters:
        baseline += _snapshot(0, 0, 0, 0)
        after += _snapshot(1, 2, 3, 4)

    with pytest.raises(ValueError, match="count blocks, not tokens"):
        prefix_cache_counter_delta(baseline, after)


def _series(hits, queries, *, family="vllm:prefix_cache", engine="0"):
    return (
        f'{family}_hits_total{{engine="{engine}"}} {hits}\n'
        f'{family}_queries_total{{engine="{engine}"}} {queries}\n'
    )


def test_prefix_cache_counter_window_equals_the_measured_delta_only():
    measured_start = 100
    # Warmup adds 8 query tokens. The scrape at the window start is already 4 tokens
    # into the measured run, so the baseline has to be the last pre-window sample.
    samples = [
        (0, _series(0, 0)),
        (40, _series(1, 8)),
        (measured_start, _series(3, 12)),
        (160, _series(5, 18)),
    ]
    delta = prefix_cache_counter_window(samples, measured_start)
    assert delta["query_tokens"] == 10
    assert delta["hit_tokens"] == 4
    assert delta["hit_rate"] == 4 / 10
    assert set(delta) == {"hit_tokens", "query_tokens", "hit_rate", "engines"}
    assert delta["engines"]["0"] == {"hit_tokens": 4, "query_tokens": 10, "hit_rate": 0.4}


def test_prefix_cache_counter_window_rejects_a_missing_prewindow_sample():
    measured_start = 100
    inside = [(measured_start, _series(0, 4)), (140, _series(2, 9))]
    with pytest.raises(ValueError, match="unavailable: no prometheus sample before measured window"):
        prefix_cache_counter_window(inside, measured_start)
    with pytest.raises(ValueError, match="unavailable: no prometheus sample in the measured window"):
        prefix_cache_counter_window([(0, _series(1, 4))], measured_start)


def test_prefix_cache_counter_window_rejects_regression_inside_the_window():
    # An earlier warmup scrape is lower. Using it as the baseline would hide the regression.
    samples = [
        (0, _series(0, 0)),
        (10, _series(1, 5)),
        (20, _series(9, 40)),
        (40, _series(8, 30)),
    ]
    with pytest.raises(ValueError, match="decreased"):
        prefix_cache_counter_window(samples, 30)


def test_prefix_cache_counter_window_rejects_legacy_block_counters():
    samples = [
        (0, _series(0, 0)),
        (10, _series(1, 2, family="vllm:gpu_prefix_cache")),
        (30, _series(2, 4)),
    ]
    with pytest.raises(ValueError, match="count blocks, not tokens"):
        prefix_cache_counter_window(samples, 20)


def test_prefix_cache_counter_window_rejects_mismatched_series():
    samples = [
        (0, _series(0, 0, engine="0")),
        (10, _series(1, 2, engine="0")),
        (30, _series(2, 4, engine="1")),
    ]
    with pytest.raises(ValueError, match="different"):
        prefix_cache_counter_window(samples, 20)
