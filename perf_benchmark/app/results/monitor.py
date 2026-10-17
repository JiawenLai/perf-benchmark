"""Bounded previews of the existing diagnostic metrics; never formal benchmark results."""

import asyncio
import math
from time import time

from aiohttp import ClientError, ClientSession, ClientTimeout, web
import orjson

from .observation import BACKENDS, context, get_json
from .projections import DIAGNOSTIC_RETENTION_SECONDS, choice, time_range, unix_ms
from .service import SERVICE


# These names and units match the fixed observation dashboard. No caller PromQL.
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
    "DCGM_FI_DEV_GPU_UTIL": ("GPU 利用率", "%"),
    "DCGM_FI_DEV_FB_USED": ("GPU 显存使用", "MB"),
}
GROUPS = (
    ("client", "工具自身", 10, "perf_benchmark_resource", tuple(METRICS)[:6]),
    ("service", "推理服务", 6, None, tuple(METRICS)[6:10]),
    ("gpu", "GPU", 4, None, tuple(METRICS)[10:]),
)
LABELS = ("process", "instance", "model_name", "engine", "UUID", "gpu")


def _series(payload, names, limit, start, end):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise ValueError("invalid diagnostic payload")
    result = payload["data"]["result"]
    if payload.get("status") != "success" or payload["data"]["resultType"] != "matrix" or not isinstance(result, list):
        raise ValueError("invalid diagnostic matrix")
    rows = []
    # Wire bytes are independently limited by get_json to 4 MiB before decoding.
    for series in result:
        if not isinstance(series, dict) or not isinstance(series.get("metric"), dict):
            raise ValueError("invalid diagnostic series labels")
        labels = series["metric"]
        name = labels.get("metric") if labels.get("__name__") == "perf_benchmark_resource" else labels.get("__name__")
        if name not in names:
            continue
        points = []
        values = series.get("values", [])
        if not isinstance(values, list) or len(values) > 60:
            raise ValueError("diagnostic point limit exceeded")
        for stamp, raw in values:
            stamp, value = float(stamp) * 1000, float(raw)
            if math.isfinite(stamp) and math.isfinite(value) and start <= stamp <= end:
                if points and stamp <= points[-1]["time"]:
                    raise ValueError("diagnostic points not ordered")
                points.append({"time": stamp, "value": value})
        if not points:
            continue
        title, unit = METRICS[name]
        rows.append({"metric": name, "name": title, "unit": unit,
                     "labels": {key: str(labels[key])[:160] for key in LABELS if key in labels},
                     "points": points, "value": points[-1]["value"], "last_sample_ms": points[-1]["time"],
                     "state": "available" if end - points[-1]["time"] <= 30_000 else "stale"})
    rows.sort(key=lambda row: (names.index(row["metric"]), row["labels"].get("process") != "benchmark_total", str(row["labels"])))
    return rows[:limit], len(rows) > limit


async def monitor(request):
    allowed = {"trial", "from", "to"}
    if set(request.query) - allowed:
        raise ValueError("monitor accepts only trial/from/to")
    run_id = request.match_info["run_id"]
    run, observation = await request.app[SERVICE].read(lambda: context(request.app[SERVICE], run_id))
    selected_start, selected_end = time_range(request.query, run)
    end = min(selected_end, int(time() * 1000))
    start = max(selected_start, end - 300_000)
    cutoff = int((time() - DIAGNOSTIC_RETENTION_SECONDS) * 1000)
    finished = unix_ms(run.finished_at)
    expired = end < cutoff or (finished is not None and finished < cutoff)
    settings = observation.get("settings", {})
    targets = settings.get("targets", {})
    identity = orjson.dumps(run_id).decode()
    selectors = 'benchmark_run_id=' + identity + ',observer_replay="0"'
    async with ClientSession(timeout=ClientTimeout(total=4)) as client:
        async def group(kind, title, limit, resource, names):
            configured = bool(settings.get("enabled")) if kind == "client" else bool(targets.get("engines" if kind == "service" else "gpu"))
            base = {"group": kind, "name": title, "scope": "run_resource", "series": [], "series_limit": limit,
                    "state": "not_configured" if not configured else "expired" if expired else "no_samples",
                    "truncated": False}
            if not configured or expired or start > end:
                return base
            query = (resource + '{' + selectors + ',metric=~"' + '|'.join(names) + '"}' if resource else
                     '{' + selectors + ',job="' + ('inference' if kind == "service" else 'gpu') +
                     '",__name__=~"' + '|'.join(names) + '"}')
            try:
                payload = await get_json(client, request.app[BACKENDS]["prometheus"] + "/api/v1/query_range", {
                    "query": query, "start": start / 1000, "end": end / 1000,
                    "step": max(1, math.ceil((end - start) / 59_000)),
                })
                rows, truncated = _series(payload, names, limit, start, end)
                return {**base, "series": rows, "truncated": truncated,
                        "state": "available" if any(row["state"] == "available" for row in rows) else "stale" if rows else "no_samples"}
            except (ClientError, TimeoutError):
                return {**base, "state": "backend_unreachable"}
            except (ValueError, KeyError, TypeError, OverflowError):
                return {**base, "state": "invalid_response"}
        items = await asyncio.gather(*(group(*spec) for spec in GROUPS))
    return web.json_response({"items": items, "from_ms": start, "to_ms": end,
                              "selected_from_ms": selected_start, "selected_to_ms": selected_end,
                              "trial": choice(request.query, "trial"), "scope": "run_resource",
                              "point_limit": 60, "wire_limit_bytes": 4 * 1024 * 1024,
                              "message": "所选范围末五分钟；资源以 Run 标签关联，不能归为某个 Trial 独占。"})
