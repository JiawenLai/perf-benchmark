"""Bounded previews of diagnostics, with explicit source time and target identity."""

import asyncio
import hashlib
import math
from time import time

from aiohttp import ClientError, web
import orjson

from perf_benchmark.integrations.diagnostic_queries import MetricQuery, read_range_samples, shared_gpu_matchers
from perf_benchmark.integrations.device_metrics import DEVICE_GAUGES, device_identity
from .observation import BACKENDS, CLIENT, context, shared_gpu_rows, shared_gpu_window
from .projections import DIAGNOSTIC_RETENTION_SECONDS, choice, time_range, unix_ms
from .service import SERVICE


METRICS = {
    "cpu_percent": ("CPU · 100% 为一核", "%"),
    "rss_bytes": ("RSS", "bytes"),
    "loop_lag_seconds": ("事件循环延迟", "s"),
    "queued": ("Writer 等待记录", "records"),
    "processing": ("Writer 处理中记录", "records"),
    "state_age_seconds": ("主进程快照年龄", "s"),
    "vllm:num_requests_running": ("vLLM 运行请求", "requests"),
    "vllm:num_requests_waiting": ("vLLM 等待请求", "requests"),
    "sglang:num_running_reqs": ("SGLang 运行请求", "requests"),
    "sglang:num_queue_reqs": ("SGLang 等待请求", "requests"),
    **{name: (gauge.title, gauge.unit) for name, gauge in DEVICE_GAUGES.items()},
}
GROUPS = (
    ("client", "工具自身", 10, tuple(METRICS)[:6]),
    ("service", "推理服务", 6, tuple(METRICS)[6:10]),
    ("gpu", "GPU / NPU", 4, tuple(DEVICE_GAUGES)),
)
LABELS = ("process", "instance", "model_name", "engine", "UUID", "gpu", "gpu_target_id", "id", "vdie_id")


def _queries(kind, names, selectors):
    result = []
    for name in names:
        if kind == "client":
            suffix = "{" + selectors + ',metric=' + orjson.dumps(name).decode() + "}"
            sampled = name in {"cpu_percent", "rss_bytes"}
            result.append(MetricQuery("perf_benchmark_resource", "perf_benchmark_resource" + suffix,
                "perf_benchmark_resource_sample_unixtime" + suffix if sampled else None,
                "perf_benchmark_resource_available" + suffix if sampled else None))
        else:
            result.append(MetricQuery(name, name + "{" + selectors + ',job="' +
                                      ("gpu" if kind == "gpu" else "inference") + '"}'))
    return result


def _gpu_issues(samples):
    """Validate device scope per evaluation tick before any display truncation."""
    issues, devices = {}, {}
    for index, row in enumerate(samples):
        key, uuid, invalid = device_identity(row["metric"], row["labels"])
        for point in row["points"]:
            tick = point["evaluated_at_ms"]
            if invalid:
                issues[index, tick] = invalid
            elif point["reason"] not in {"missing", "outside_window", "invalid_identity"}:
                device = devices.setdefault((key, tick), {"uuids": set(), "metrics": {}})
                if uuid:
                    device["uuids"].add(uuid)
                device["metrics"].setdefault(row["metric"], []).append((index, point["reason"]))
    for (_, tick), device in devices.items():
        for candidates in device["metrics"].values():
            reason = ("invalid_identity" if len(device["uuids"]) > 1 else
                      "duplicate_series" if len(candidates) > 1 and
                      not all(reason == "unmatched_sample" for _, reason in candidates) else None)
            if reason:
                for index, _ in candidates:
                    issues[index, tick] = reason
    return issues


def _series(samples, kind, names, limit, grid=None):
    rows = []
    issues = _gpu_issues(samples) if kind == "gpu" else {}
    selected = []
    for index, row in enumerate(samples):
        name = row["labels"].get("metric") if row["metric"] == "perf_benchmark_resource" else row["metric"]
        if name not in names:
            raise ValueError("unexpected diagnostic metric")
        series_id = hashlib.sha256(orjson.dumps([name, row["labels"]], option=orjson.OPT_SORT_KEYS)).hexdigest()[:24]
        selected.append((names.index(name), row["labels"].get("process") != "benchmark_total", series_id, index, name))
    for _, _, series_id, index, name in sorted(selected)[:limit]:
        row = samples[index]
        identity = row["labels"]
        sampled = name in {"cpu_percent", "rss_bytes"}
        basis = "collector_sample" if sampled else "prometheus_sample"
        age = 4000 if sampled else 15000 if kind == "gpu" else 30000
        points, last_observation = [], None
        by_tick = {point["evaluated_at_ms"]: point for point in row["points"]}
        for tick in grid if grid is not None else sorted(by_tick):
            raw = by_tick.get(tick, {"evaluated_at_ms": tick, "sample_at_ms": None, "value": None,
                                    "availability": "unavailable", "reason": "missing"})
            reason = issues.get((index, raw["evaluated_at_ms"]), raw["reason"])
            if reason is None:
                last_observation = {key: raw[key] for key in ("value", "sample_at_ms", "evaluated_at_ms")}
                if raw["evaluated_at_ms"] - raw["sample_at_ms"] > age:
                    reason = "stale"
            points.append({**raw, "value": raw["value"] if reason is None else None,
                           "availability": "available" if reason is None else "unavailable", "reason": reason,
                           "state": "fresh" if reason is None else "stale" if reason == "stale" else "unknown"})
        latest = points[-1]
        title, unit = METRICS[name]
        rows.append({"series_id": series_id, "metric": name, "name": title, "unit": unit,
                     "identity": identity, "labels": {key: identity[key][:160] for key in LABELS if key in identity},
                     "points": points, "value": latest["value"], "state": latest["state"], "reason": latest["reason"],
                     "last_observation": last_observation, "sample_time_basis": basis, "max_age_ms": age,
                     "available_evaluations": sum(point["availability"] == "available" for point in points),
                     "evaluation_count": len(points)})
    return rows, len(samples) > limit


async def monitor(request):
    if set(request.query) - {"trial", "from", "to", "group", "device"}:
        raise ValueError("monitor accepts only trial/from/to/group/device")
    selected_group = request.query.get("group")
    selected_device = request.query.get("device")
    if selected_device and selected_group != "gpu":
        raise ValueError("device requires group=gpu")
    groups = GROUPS if selected_group is None else tuple(spec for spec in GROUPS if spec[0] == selected_group)
    if not groups:
        raise ValueError("monitor group must be client, service, or gpu")
    run_id = request.match_info["run_id"]
    run, observation = await request.app[SERVICE].read(lambda: context(request.app[SERVICE], run_id))
    selected_start, selected_end = time_range(request.query, run)
    end = min(selected_end, int(time() * 1000))
    start = max(selected_start, end - 300_000)
    step = max(1000, math.ceil((end - start) / 59000) * 1000)
    count = max(0, (end - start) // step + 1)
    first = end - (count - 1) * step
    cutoff = int((time() - DIAGNOSTIC_RETENTION_SECONDS) * 1000)
    finished = unix_ms(run.finished_at)
    expired = end < cutoff or (finished is not None and finished < cutoff)
    settings = observation.get("settings", {})
    targets = settings.get("targets", {})
    shared_gpu = targets.get("shared_gpu") or ()
    selectors = 'benchmark_run_id=' + orjson.dumps(run_id).decode() + ',observer_replay="0"'

    async def group(kind, title, limit, names):
        shared = kind == "gpu" and bool(shared_gpu)
        configured = shared or (bool(settings.get("enabled")) if kind == "client"
                                else bool(targets.get("engines" if kind == "service" else "gpu")))
        base = {"group": kind, "name": title, "scope": "shared_device" if shared else "run_resource",
                "series": [], "series_limit": limit,
                "state": "not_configured" if not configured else "expired" if expired else "no_samples", "truncated": False}
        if not configured or expired or count == 0:
            return base
        group_first, group_end = first, end
        try:
            if shared:
                lower, upper = shared_gpu_window(run, start, end)
                if lower > upper:
                    return base
                group_first = upper - (upper - lower) // step * step
                group_end = upper
                base["query_window"] = {"from_ms": group_first, "to_ms": group_end,
                                        "evaluation_count": (group_end - group_first) // step + 1}
                matchers = shared_gpu_matchers(shared_gpu)
                queries = [MetricQuery(name, f"{name}{{{matchers}}}") for name in names]
            else:
                queries = _queries(kind, names, selectors)
            async with asyncio.timeout(4):
                samples = await read_range_samples(request.app[CLIENT], request.app[BACKENDS]["prometheus"],
                    queries, start_ms=group_first, end_ms=group_end, step_ms=step)
            if shared:
                samples = shared_gpu_rows(samples, shared_gpu, lower, upper)
            if kind == "gpu":
                devices = {}
                selected = []
                for row in samples:
                    identity, _, issue = device_identity(row["metric"], row["labels"])
                    key = orjson.dumps(tuple(identity)).decode()
                    if not issue:
                        devices[key] = identity.label
                    if key == selected_device:
                        selected.append(row)
                base["devices"] = [{"key": key, "label": label} for key, label in sorted(devices.items())]
                if selected_device:
                    samples = selected
            rows, truncated = _series(samples, kind, names, limit, range(group_first, group_end + 1, step))
            state = ("available" if any(row["state"] == "fresh" for row in rows) else
                     "stale" if any(row["state"] == "stale" for row in rows) else
                     "unknown" if rows or kind == "client" else "no_samples")
            return {**base, "series": rows, "truncated": truncated, "state": state}
        except (ClientError, TimeoutError):
            return {**base, "state": "backend_unreachable"}
        except (ValueError, KeyError, TypeError, OverflowError):
            return {**base, "state": "invalid_response"}

    tasks = [asyncio.create_task(group(*spec)) for spec in groups]
    try:
        items = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return web.json_response({"items": items, "from_ms": start, "to_ms": end,
                              "step_ms": step, "evaluation_count": count,
                              "selected_from_ms": selected_start, "selected_to_ms": selected_end,
                              "trial": choice(request.query, "trial"), "scope": "run_resource",
                              "point_limit": 60, "wire_limit_bytes": 4 * 1024 * 1024,
                              "message": "所选范围末五分钟；截至所选结束时刻的查询点，资源以 Run 关联，不能归为某个 Trial 独占。"})
