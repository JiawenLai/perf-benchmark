"""Offline delta of saved vLLM prefix-cache counters.

``dataset generate`` does not call this module and it does not scrape Prometheus.
Pass two ``/metrics`` text snapshots taken around a sequential run, then compare
the delta with the manifest's ``theoretical_prefix_hit_rate``. The counters are
service observations; they are not a second definition of the synthetic rate.
"""

import math
import re


_FAMILIES = (
    ("vllm:prefix_cache_queries", "vllm:prefix_cache_hits"),
    ("vllm:gpu_prefix_cache_queries", "vllm:gpu_prefix_cache_hits"),
)
_SAMPLE = re.compile(
    r"^(?P<name>[A-Za-z_:][A-Za-z0-9_:]*)"
    r"(?:\{(?P<labels>[^{}]*)\})?"
    r"\s+(?P<value>\S+)"
    r"(?:\s+\d+)?$"
)


def _metric_kind(name):
    base = name[:-6] if name.endswith("_total") else name
    for index, (queries, hits) in enumerate(_FAMILIES):
        if base == queries:
            return index, "queries"
        if base == hits:
            return index, "hits"
    return None


def _parse_labels(body, line_no):
    if not body:
        return ()
    labels = []
    index, length = 0, len(body)
    while index < length:
        while index < length and body[index] in ", \t":
            index += 1
        if index >= length:
            break
        end = body.find("=", index)
        key = body[index:end]
        if end <= index or not key.isidentifier():
            raise ValueError(f"invalid prometheus label on line {line_no}")
        if end + 1 >= length or body[end + 1] != '"':
            raise ValueError(f"invalid prometheus label on line {line_no}")
        index = end + 2
        chars = []
        while index < length and body[index] != '"':
            if body[index] == "\\":
                if index + 1 >= length or body[index + 1] not in {'\\', '"', "n"}:
                    raise ValueError(f"invalid prometheus label on line {line_no}")
                chars.append({"\\": "\\", '"': '"', "n": "\n"}[body[index + 1]])
                index += 2
                continue
            chars.append(body[index])
            index += 1
        if index >= length or body[index] != '"':
            raise ValueError(f"invalid prometheus label on line {line_no}")
        index += 1
        labels.append((key, "".join(chars)))
    return tuple(sorted(labels))


def _parse_exposition(text):
    if not isinstance(text, str):
        raise ValueError("prometheus snapshot must be text")
    samples = {}
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _SAMPLE.match(line)
        if match is None:
            raise ValueError(f"invalid prometheus sample on line {line_no}")
        kind = _metric_kind(match.group("name"))
        if kind is None:
            continue
        value = match.group("value")
        try:
            number = float(value)
        except ValueError:
            number = math.nan
        if not math.isfinite(number) or number < 0:
            raise ValueError(f"invalid prometheus counter on line {line_no}")
        key = (kind[0], kind[1], _parse_labels(match.group("labels"), line_no))
        if key in samples:
            raise ValueError(f"duplicate prometheus sample on line {line_no}")
        samples[key] = number
    return samples


def _rate(hits, queries):
    if queries == 0:
        if hits > 0 and not math.isclose(hits, 0, rel_tol=0, abs_tol=1e-9):
            raise ValueError("prometheus prefix-cache hits increased without queries")
        return None
    return hits / queries


def prefix_cache_counter_delta(baseline, after):
    """Subtract two exposition snapshots of one vLLM prefix-cache counter family.

    Series identity is the metric role plus labels. ``engine`` groups a data-parallel
    rank when that label is present; series without it share an empty engine key.
    A counter that moves backwards is rejected. The returned hit rate is the token
    ratio of those counters only.
    """
    before, later = _parse_exposition(baseline), _parse_exposition(after)
    families = {key[0] for key in before} | {key[0] for key in later}
    if not families:
        raise ValueError("prometheus snapshots have no vLLM prefix-cache counters")
    if len(families) != 1:
        raise ValueError("prometheus snapshots mix prefix-cache counter families")
    if set(before) != set(later):
        raise ValueError("prometheus snapshots have different prefix-cache series")
    engines, hit_total, query_total = {}, 0.0, 0.0
    for key, start in before.items():
        delta = later[key] - start
        if delta < 0 and not math.isclose(delta, 0, rel_tol=0, abs_tol=1e-9):
            raise ValueError("prometheus prefix-cache counter decreased")
        if delta < 0:
            delta = 0.0
        engine = dict(key[2]).get("engine", "")
        bucket = engines.setdefault(engine, {"hit_tokens": 0.0, "query_tokens": 0.0})
        field = "hit_tokens" if key[1] == "hits" else "query_tokens"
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
