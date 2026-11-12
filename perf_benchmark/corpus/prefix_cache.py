"""Delta of saved vLLM prefix-cache token counters.

``dataset generate`` does not call this module and it does not scrape Prometheus.
Pass two ``/metrics`` text snapshots taken around a sequential run, then compare
the delta with the manifest's ``theoretical_prefix_hit_rate``. Timestamped samples
use the last scrape before the measured window as the baseline. A run observer may
pass those samples; this module still does not scrape, persist metrics, or redefine
usage ``token_cache_*``. The counters are service observations, not a second
definition of the synthetic rate.
"""

import math
from collections.abc import Sequence

from prometheus_client.parser import text_string_to_metric_families


_COUNTER_FAMILIES = {
    "vllm:prefix_cache": "local",
    "vllm:external_prefix_cache": "external",
    "vllm:gpu_prefix_cache": "legacy",
}
_TOKEN_FAMILIES = ("local", "external")


def _counter_family(name):
    prefix, _, role = name.removesuffix("_total").rpartition("_")
    family = _COUNTER_FAMILIES.get(prefix) if role in {"hits", "queries"} else None
    return family, role


def _metric_kind(name):
    family, role = _counter_family(name)
    if family == "legacy":
        raise ValueError("legacy vLLM GPU prefix-cache counters count blocks, not tokens")
    return role if family == "local" else None


def _prometheus_samples(text):
    for metric in text_string_to_metric_families(text):
        yield from metric.samples


def _parse_exposition(text):
    if not isinstance(text, str):
        raise ValueError("prometheus snapshot must be text")
    samples = {}
    for sample in _prometheus_samples(text):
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


def _parse_token_families(text):
    counters = {family: {"hits": {}, "queries": {}} for family in _TOKEN_FAMILIES}
    invalid = set()
    legacy = False
    if not isinstance(text, str):
        return counters, set(_TOKEN_FAMILIES), legacy

    # Parse each sample independently so one malformed family cannot terminate the
    # parser before it reads valid samples from the other family.
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        leading = line.partition("{")[0].split(maxsplit=1)
        family = _counter_family(leading[0])[0] if leading else None
        if leading and family is None:
            continue
        try:
            for sample in _prometheus_samples(line):
                family, role = _counter_family(sample.name)
                if family == "legacy":
                    legacy = True
                elif family in counters:
                    values = counters[family][role]
                    labels = tuple(sorted(sample.labels.items()))
                    value = sample.value
                    if labels in values or not math.isfinite(value) or value < 0:
                        invalid.add(family)
                    else:
                        values[labels] = value
        except (ValueError, OverflowError):
            if family == "legacy":
                legacy = True
            elif family in counters:
                invalid.add(family)
            else:
                # In the labels-first syntax a malformed row may hide its metric name.
                invalid.update(_TOKEN_FAMILIES)
    return counters, invalid, legacy


def _counter_series_delta(before, after):
    labels = before["hits"].keys()
    if labels != before["queries"].keys() or labels != after["hits"].keys() or labels != after["queries"].keys():
        return "prefix_cache_series_mismatch", []

    groups = {}
    for identity in sorted(labels):
        hits = after["hits"][identity] - before["hits"][identity]
        queries = after["queries"][identity] - before["queries"][identity]
        if hits < 0 or queries < 0:
            return "prefix_cache_counter_reset", []
        if hits > queries:
            reason = "prefix_cache_hits_without_queries" if queries == 0 else "prefix_cache_series_mismatch"
            return reason, []

        series_labels = dict(identity)
        model_name, engine = series_labels.get("model_name"), series_labels.get("engine")
        row = groups.setdefault((model_name, engine), {
            "model_name": model_name, "engine": engine, "hit_tokens": 0.0, "query_tokens": 0.0,
        })
        row["hit_tokens"] += hits
        row["query_tokens"] += queries

    series = list(groups.values())
    for row in series:
        hits, queries = row["hit_tokens"], row["query_tokens"]
        if not math.isfinite(queries):
            return "prefix_cache_parse_failed", []
        row["hit_rate"] = _rate(hits, queries)
    return None, series


def prefix_cache_counter_families(baseline: str, after: str) -> dict:
    """Report independent local and external vLLM token counter deltas.

    The complete labels must match between queries and hits and across both snapshots.
    Deltas from matched series are summed by model and engine within each family.
    """
    before, before_invalid, before_legacy = _parse_token_families(baseline)
    later, later_invalid, later_legacy = _parse_token_families(after)
    invalid = before_invalid | later_invalid
    result = {}
    for family in _TOKEN_FAMILIES:
        series = []
        if family in invalid:
            reason = "prefix_cache_parse_failed"
        elif not any(before[family].values()) and not any(later[family].values()):
            reason = "prefix_cache_counters_missing"
            if family == "local" and (before_legacy or later_legacy):
                reason = "prefix_cache_legacy_block_counters"
        else:
            reason, series = _counter_series_delta(before[family], later[family])
        result[family] = {"reason": reason, "series": series}
    return result


def _finite_timestamp(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite timestamp")
    return value


def prefix_cache_counter_window(samples, measured_start):
    """Subtract the measured window of timestamped vLLM prefix-cache snapshots.

    ``samples`` is a sequence of ``(timestamp, exposition)``. The baseline is the
    last sample strictly before ``measured_start``; the end is the last sample at
    or after it. Warmup scrapes remain in the baseline and stay out of the delta.
    The hit rate is still hits divided by queries. No sample before the measured
    window makes the delta unavailable: this raises and does not report zero or
    reuse an in-window scrape.
    """
    start = _finite_timestamp(measured_start, "measured window start")
    try:
        pairs = list(samples)
    except TypeError as exc:
        raise ValueError("prometheus samples must be timestamped snapshots") from exc
    ordered = []
    for item in pairs:
        if isinstance(item, (str, bytes)) or not isinstance(item, Sequence) or len(item) != 2:
            raise ValueError("prometheus sample must be a timestamp and exposition text")
        timestamp, text = item
        ordered.append((_finite_timestamp(timestamp, "prometheus sample timestamp"), text))
    ordered.sort(key=lambda item: item[0])
    baseline = after = None
    for timestamp, text in ordered:
        if timestamp < start:
            baseline = text
        else:
            after = text
    if baseline is None:
        raise ValueError(
            "prefix-cache counter delta unavailable: "
            "no prometheus sample before measured window start"
        )
    if after is None:
        raise ValueError(
            "prefix-cache counter delta unavailable: no prometheus sample in the measured window"
        )
    return prefix_cache_counter_delta(baseline, after)
