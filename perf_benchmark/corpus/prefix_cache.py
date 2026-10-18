"""Offline delta of saved vLLM prefix-cache token counters.

``dataset generate`` does not call this module and it does not scrape Prometheus.
Pass two ``/metrics`` text snapshots taken around a sequential run, then compare
the delta with the manifest's ``theoretical_prefix_hit_rate``. The counters are
service observations; they are not a second definition of the synthetic rate.
"""

import math

from prometheus_client.parser import text_string_to_metric_families


def _metric_kind(name):
    base = name.removesuffix("_total")
    if base in {"vllm:gpu_prefix_cache_queries", "vllm:gpu_prefix_cache_hits"}:
        raise ValueError("legacy vLLM GPU prefix-cache counters count blocks, not tokens")
    if base == "vllm:prefix_cache_queries":
        return "queries"
    if base == "vllm:prefix_cache_hits":
        return "hits"
    return None


def _parse_exposition(text):
    if not isinstance(text, str):
        raise ValueError("prometheus snapshot must be text")
    samples = {}
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            kind = _metric_kind(sample.name)
            if kind is None:
                continue
            number = sample.value
            if not math.isfinite(number) or number < 0:
                raise ValueError(f"invalid prometheus counter {sample.name}")
            key = (kind, tuple(sorted(sample.labels.items())))
            if key in samples:
                raise ValueError(f"duplicate prometheus sample {sample.name}")
            samples[key] = number
    return samples


def _rate(hits, queries):
    if queries == 0:
        if hits > 0 and not math.isclose(hits, 0, rel_tol=0, abs_tol=1e-9):
            raise ValueError("prometheus prefix-cache hits increased without queries")
        return None
    return hits / queries


def prefix_cache_counter_delta(baseline, after):
    """Subtract two exposition snapshots of vLLM prefix-cache token counters.

    Series identity is the metric role plus labels. ``engine`` groups a data-parallel
    rank when that label is present; series without it share an empty engine key.
    A counter that moves backwards is rejected, as are legacy GPU counters measured
    in blocks. The returned hit rate is the token ratio of the current counters only.
    """
    before, later = _parse_exposition(baseline), _parse_exposition(after)
    if not before and not later:
        raise ValueError("prometheus snapshots have no vLLM prefix-cache counters")
    if set(before) != set(later):
        raise ValueError("prometheus snapshots have different prefix-cache series")
    engines, hit_total, query_total = {}, 0.0, 0.0
    for key, start in before.items():
        delta = later[key] - start
        if delta < 0 and not math.isclose(delta, 0, rel_tol=0, abs_tol=1e-9):
            raise ValueError("prometheus prefix-cache counter decreased")
        if delta < 0:
            delta = 0.0
        engine = dict(key[1]).get("engine", "")
        bucket = engines.setdefault(engine, {"hit_tokens": 0.0, "query_tokens": 0.0})
        field = "hit_tokens" if key[0] == "hits" else "query_tokens"
        bucket[field] += delta
        if field == "hit_tokens":
            hit_total += delta
        else:
            query_total += delta
    rendered = {
        engine: {**bucket, "hit_rate": _rate(bucket["hit_tokens"], bucket["query_tokens"])}
        for engine, bucket in engines.items()
    }
    return {
        "hit_tokens": hit_total,
        "query_tokens": query_total,
        "hit_rate": _rate(hit_total, query_total),
        "engines": rendered,
    }
