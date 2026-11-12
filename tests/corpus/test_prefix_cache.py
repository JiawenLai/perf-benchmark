import pytest
from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest

from perf_benchmark.corpus.prefix_cache import (
    prefix_cache_counter_delta,
    prefix_cache_counter_families,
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


def test_prefix_cache_counter_families_group_matched_series_by_model_and_engine():
    before = (
        'vllm:prefix_cache_hits_total{model_name="a",engine="0",worker="0"} 3\n'
        'vllm:prefix_cache_queries_total{model_name="a",engine="0",worker="0"} 10\n'
        'vllm:prefix_cache_hits_total{engine="0",model_name="a",worker="1"} 4\n'
        'vllm:prefix_cache_queries_total{worker="1",model_name="a",engine="0"} 15\n'
        'vllm:prefix_cache_hits_total{model_name="b",engine="0"} 5\n'
        'vllm:prefix_cache_queries_total{model_name="b",engine="0"} 15\n'
        'vllm:external_prefix_cache_hits 0\n'
        'vllm:external_prefix_cache_queries 2\n'
    )
    after = (
        'vllm:prefix_cache_hits_total{engine="0",model_name="a",worker="0"} 9\n'
        'vllm:prefix_cache_queries_total{model_name="a",engine="0",worker="0"} 20\n'
        'vllm:prefix_cache_hits_total{engine="0",model_name="a",worker="1"} 8\n'
        'vllm:prefix_cache_queries_total{worker="1",model_name="a",engine="0"} 25\n'
        'vllm:prefix_cache_hits_total{model_name="b",engine="0"} 7\n'
        'vllm:prefix_cache_queries_total{model_name="b",engine="0"} 23\n'
        'vllm:external_prefix_cache_hits 2\n'
        'vllm:external_prefix_cache_queries 12\n'
    )

    assert prefix_cache_counter_families(before, after) == {
        "local": {"reason": None, "series": [
            {"model_name": "a", "engine": "0", "hit_tokens": 10.0, "query_tokens": 20.0, "hit_rate": 0.5},
            {"model_name": "b", "engine": "0", "hit_tokens": 2.0, "query_tokens": 8.0, "hit_rate": 0.25},
        ]},
        "external": {"reason": None, "series": [
            {"model_name": None, "engine": None, "hit_tokens": 2.0, "query_tokens": 10.0, "hit_rate": 0.2},
        ]},
    }


@pytest.mark.parametrize("local_before, local_after, reason", [
    ("", "", "prefix_cache_counters_missing"),
    (_series(3, 8, family="vllm:gpu_prefix_cache"), "", "prefix_cache_legacy_block_counters"),
    (_series(3, 8), _series(1, 11), "prefix_cache_counter_reset"),
    (_series(3, 8).replace('engine="0"', 'engine="0",worker="a"'),
     _series(6, 11).replace('engine="0"', 'engine="0",worker="b"'),
     "prefix_cache_series_mismatch"),
    (_series(3, 8).replace('_hits_total{engine="0"}', '_hits_total{engine="0",worker="a"}'),
     _series(6, 11).replace('_hits_total{engine="0"}', '_hits_total{engine="0",worker="a"}'),
     "prefix_cache_series_mismatch"),
    (_series(3, 8), _series("NaN", 11), "prefix_cache_parse_failed"),
    (_series(3, 8), _series("broken", 11), "prefix_cache_parse_failed"),
    (_series(3, 8), _series(6, 11) + 'vllm:prefix_cache_hits{engine="0"} 7\n', "prefix_cache_parse_failed"),
    (_series(3, 8), _series(4, 8), "prefix_cache_hits_without_queries"),
    (_series(3, 8), _series(5, 9), "prefix_cache_series_mismatch"),
], ids=[
    "missing", "legacy", "reset", "changed-labels", "unpaired-labels", "non-finite", "malformed",
    "duplicate", "hits-without-queries", "hits-exceed-queries",
])
def test_prefix_cache_counter_families_preserve_external_when_local_is_unavailable(local_before, local_after, reason):
    before = local_before + _series(5, 10, family="vllm:external_prefix_cache")
    after = local_after + _series(8, 16, family="vllm:external_prefix_cache")

    result = prefix_cache_counter_families(before, after)

    assert result["local"] == {"reason": reason, "series": []}
    assert result["external"] == {"reason": None, "series": [
        {"model_name": None, "engine": "0", "hit_tokens": 3.0, "query_tokens": 6.0, "hit_rate": 0.5},
    ]}


def test_prefix_cache_counter_families_keep_zero_queries_and_ignore_legacy_with_token_counters():
    snapshot = _series(5, 10) + _series(3, 8, family="vllm:gpu_prefix_cache")

    result = prefix_cache_counter_families(snapshot, snapshot)

    assert result == {
        "local": {"reason": None, "series": [
            {"model_name": None, "engine": "0", "hit_tokens": 0.0, "query_tokens": 0.0, "hit_rate": None},
        ]},
        "external": {"reason": "prefix_cache_counters_missing", "series": []},
    }


def test_prefix_cache_counter_families_preserve_small_deltas_of_large_integer_counters():
    before = _series(9007199254740992, 9007199254740992)
    after = _series(9007199254740993, 9007199254740994)

    result = prefix_cache_counter_families(before, after)

    assert result["local"] == {"reason": None, "series": [
        {"model_name": None, "engine": "0", "hit_tokens": 1.0, "query_tokens": 2.0, "hit_rate": 0.5},
    ]}


def test_prefix_cache_counter_families_preserve_exported_labels_when_external_row_is_malformed():
    model_name = 'model{a}\\revision\n"test"\u2028next'

    def snapshot(hits, queries):
        registry = CollectorRegistry()
        for role, value in (("hits", hits), ("queries", queries)):
            Counter(f"vllm:prefix_cache_{role}", "Prefix cache tokens", ["engine", "model_name"],
                    registry=registry).labels("0", model_name).inc(value)
        return generate_latest(registry).decode("utf-8")

    result = prefix_cache_counter_families(
        snapshot(3, 5), snapshot(6, 10) + 'vllm:external_prefix_cache_queries_total{engine="0"} broken\n',
    )

    assert result == {
        "local": {"reason": None, "series": [
            {"model_name": model_name, "engine": "0", "hit_tokens": 3.0, "query_tokens": 5.0, "hit_rate": 0.6},
        ]},
        "external": {"reason": "prefix_cache_parse_failed", "series": []},
    }
