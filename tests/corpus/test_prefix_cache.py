import pytest

from perf_benchmark.corpus.prefix_cache import prefix_cache_counter_delta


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
    legacy = prefix_cache_counter_delta(
        _snapshot(1, 2, 3, 4, family="vllm:gpu_prefix_cache"),
        _snapshot(5, 10, 3, 8, family="vllm:gpu_prefix_cache"),
    )
    assert legacy["hit_tokens"] == 4
    assert legacy["query_tokens"] == 12
    assert legacy["hit_rate"] == 4 / 12


def test_prefix_cache_counter_delta_rejects_inconsistent_snapshots():
    baseline = _snapshot(0, 0, 0, 0)
    decreased = _snapshot(0, 10, 0, 10)
    with pytest.raises(ValueError, match="decreased"):
        prefix_cache_counter_delta(_snapshot(5, 10, 0, 10), decreased)
    with pytest.raises(ValueError, match="mix"):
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
