"""Bounded Prometheus projections with source timestamps; no sampling or caching."""

import asyncio
from dataclasses import dataclass
import math
import re

import orjson


PROJECTION = "perf_benchmark_projection"
WIRE_LIMIT = 4 * 1024 * 1024


@dataclass(frozen=True)
class MetricQuery:
    name: str
    selector: str
    sample_time_expression: str | None = None
    availability_selector: str | None = None


def shared_gpu_matchers(ids):
    if not ids:
        raise ValueError("shared GPU target IDs required")
    pattern = orjson.dumps("|".join(re.escape(target_id) for target_id in ids)).decode()
    return f'job="gpu-shared",gpu_target_id=~{pattern}'


async def get_json(client, url, params):
    async with client.get(url, params=params, allow_redirects=False) as response:
        response.raise_for_status()
        try:
            data = await response.content.readexactly(WIRE_LIMIT + 1)
        except asyncio.IncompleteReadError as exc:
            data = exc.partial
        else:
            raise ValueError("Diagnostic response exceeded 4 MiB")
        return orjson.loads(data)


def _expression(queries):
    branches = []
    for query in queries:
        value = query.selector
        if query.availability_selector is not None:
            value = f"({value} and ({query.availability_selector} == 1))"
        # timestamp MUST see the bare selector: wrapping it first loses source time.
        stamp = f"({query.sample_time_expression} + 0)" if query.sample_time_expression else f"timestamp({query.selector})"
        # PromQL set operators ignore __name__. Both projections need an explicit
        # metric/kind identity so different metrics with identical labels survive.
        for expression, kind in ((value, "value"), (stamp, "stamp")):
            identity = orjson.dumps(f"{query.name}:{kind}").decode()
            branches.append(f'label_replace({expression}, "{PROJECTION}", {identity}, "", "")')
    if not branches:
        raise ValueError("diagnostic metrics required")
    return " or ".join(f"({branch})" for branch in branches)


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _milliseconds(seconds):
    value = None if seconds is None else seconds * 1000
    return round(value) if value is not None and math.isfinite(value) else None


def _result(payload, result_type):
    if (not isinstance(payload, dict) or payload.get("status") != "success"
            or not isinstance(payload.get("data"), dict)):
        raise ValueError("invalid diagnostic payload")
    data = payload["data"]
    if data.get("resultType") != result_type or not isinstance(data.get("result"), list):
        raise ValueError("invalid diagnostic result type")
    return data["result"]


def _labels(series):
    if not isinstance(series, dict) or not isinstance(series.get("metric"), dict):
        raise ValueError("invalid diagnostic series")
    labels = dict(series["metric"])
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in labels.items()):
        raise ValueError("invalid diagnostic labels")
    return labels


def _samples(payload, queries, grid, result_type):
    series_list = _result(payload, result_type)
    projections = {f"{query.name}:{kind}": (query.name, kind) for query in queries for kind in ("value", "stamp")}
    grouped = {}
    for series in series_list:
        labels = _labels(series)
        projection = labels.pop(PROJECTION, None)
        raw_name = labels.pop("__name__", None)
        if projection not in projections:
            raise ValueError("unexpected diagnostic projection")
        name, kind = projections[projection]
        if (kind == "value" and raw_name != name) or (kind == "stamp" and raw_name not in {None, ""}):
            raise ValueError("invalid diagnostic projection name")
        values = series.get("values") if result_type == "matrix" else [series.get("value")]
        if not isinstance(values, list) or len(values) > 60:
            raise ValueError("diagnostic point limit exceeded")
        key = name, tuple(sorted(labels.items()))
        row = grouped.setdefault(key, {"metric": name, "labels": labels, "ticks": {}})
        previous = None
        for pair in values:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("invalid diagnostic point")
            tick = _milliseconds(_finite(pair[0]))
            if tick is None:
                raise ValueError("invalid evaluation time")
            if tick not in grid or (previous is not None and tick <= previous):
                raise ValueError("unexpected diagnostic evaluation grid")
            previous = tick
            point = row["ticks"].setdefault(tick, {})
            if kind in point:
                point["duplicate"] = True
            point[kind] = _finite(pair[1])
    rows = []
    for row in grouped.values():
        points = []
        # Keep sparse projections here. Only visible application rows get a full
        # grid, avoiding a 60x allocation multiplier for high-cardinality input.
        for tick, pair in sorted(row["ticks"].items()):
            value, stamp = pair.get("value"), pair.get("stamp")
            sample_at = _milliseconds(stamp)
            reason = ("duplicate_series" if pair.get("duplicate") else
                      "missing" if not pair else
                      "unmatched_sample" if "value" not in pair or "stamp" not in pair else
                      "invalid_value" if value is None or sample_at is None else
                      "clock_inconsistent" if sample_at > tick else None)
            points.append({"evaluated_at_ms": tick, "value": value if reason is None else None,
                           "sample_at_ms": sample_at, "availability": "available" if reason is None else "unavailable",
                           "reason": reason})
        rows.append({"metric": row["metric"], "labels": row["labels"], "points": points})
    return rows


async def read_instant_samples(client, base_url, queries, *, at_ms):
    queries = tuple(queries)
    payload = await get_json(client, base_url.rstrip("/") + "/api/v1/query", {
        "query": _expression(queries), "time": at_ms / 1000,
    })
    return _samples(payload, queries, [at_ms], "vector")


async def read_range_samples(client, base_url, queries, *, start_ms, end_ms, step_ms):
    if step_ms <= 0 or start_ms > end_ms or (end_ms - start_ms) // step_ms + 1 > 60:
        raise ValueError("invalid diagnostic range")
    grid = list(range(start_ms, end_ms + 1, step_ms))
    queries = tuple(queries)
    payload = await get_json(client, base_url.rstrip("/") + "/api/v1/query_range", {
        "query": _expression(queries), "start": start_ms / 1000, "end": end_ms / 1000, "step": step_ms / 1000,
    })
    return _samples(payload, queries, grid, "matrix")


async def read_shared_gpu_up_bounds(client, base_url, target_ids, *, start_ms, end_ms):
    """Read extrema of the stored scrape-health samples for each bound series."""
    # Prometheus 3 range selectors exclude their left endpoint. Widen by one
    # millisecond to include samples exactly at start_ms on the TSDB's grid.
    window = f"up{{{shared_gpu_matchers(target_ids)}}}[{end_ms - start_ms + 1}ms]"
    query = " or ".join(
        f'label_replace({bound}_over_time({window}), "{PROJECTION}", "up:{bound}", "", "")'
        for bound in ("min", "max")
    )
    payload = await get_json(client, base_url.rstrip("/") + "/api/v1/query", {
        "query": query, "time": end_ms / 1000, "timeout": "4s",
    })
    series_list = _result(payload, "vector")
    if payload.get("warnings") or payload.get("infos"):
        raise ValueError("incomplete scrape health result")
    grouped = {}
    for series in series_list:
        labels = _labels(series)
        if labels.get("job") != "gpu-shared" or labels.get("gpu_target_id") not in target_ids:
            continue
        projection = labels.pop(PROJECTION, None)
        pair = series.get("value")
        if (projection not in {"up:min", "up:max"} or "__name__" in labels
                or not isinstance(pair, list) or len(pair) != 2
                or _milliseconds(_finite(pair[0])) != end_ms):
            raise ValueError("invalid scrape health projection")
        value = _finite(pair[1])
        bounds = grouped.setdefault(tuple(sorted(labels.items())), {})
        if value not in {0, 1} or projection in bounds:
            raise ValueError("invalid scrape health bound")
        bounds[projection] = value
    rows = []
    for labels, bounds in grouped.items():
        minimum, maximum = bounds.get("up:min"), bounds.get("up:max")
        if minimum is None or maximum is None or minimum > maximum:
            raise ValueError("inconsistent scrape health bounds")
        rows.append((dict(labels), (minimum, maximum)))
    return rows
