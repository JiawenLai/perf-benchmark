"""Read external diagnostic backends for Grafana; never derive formal results."""

import asyncio
from time import time

from aiohttp import ClientError, ClientSession, ClientTimeout, web
import orjson

from perf_benchmark.app.results import SERVICE, choice, dashboard, time_range, unix_ms


BACKENDS = web.AppKey("diagnostic_backends", dict)


async def get_json(client, url, params):
    async with client.get(url, params=params, allow_redirects=False) as response:
        response.raise_for_status()
        # Backend limits also bound sample/entry counts; cap wire bytes before decoding.
        try:
            data = await response.content.readexactly(4 * 1024 * 1024 + 1)
        except asyncio.IncompleteReadError as exc:
            data = exc.partial
        else:
            raise ValueError("Diagnostic response exceeded 4 MiB")
        return orjson.loads(data)


def context(service, run_id):
    reader = service.catalog.reader(run_id)
    return reader.run_record(run_id), reader.measurements(run_id, scope="run", scope_id=run_id).get("observation", {})


async def coverage(request):
    run_id = request.match_info["run_id"]
    run, observation = await request.app[SERVICE].read(lambda: context(request.app[SERVICE], run_id))
    start, end = time_range(request.query, run)
    settings = observation.get("settings", {})
    targets = settings.get("targets", {})
    items = []
    query = f'up{{benchmark_run_id={orjson.dumps(run_id).decode()},observer_replay="0"}}'
    samples, error = [], None
    if observation and end >= int((time() - 86400) * 1000):
        try:
            async with ClientSession(timeout=ClientTimeout(total=4)) as client:
                payload = await get_json(client, request.app[BACKENDS]["prometheus"] + "/api/v1/query_range", {
                    "query": query, "start": start / 1000, "end": end / 1000,
                    "step": max(2, (end - start) / 200_000),
                })
                samples = payload["data"]["result"]
        except (ClientError, TimeoutError, ValueError, KeyError):
            error = "无可用数据：诊断后端不可达或响应无效"
    for kind, job, label in (("benchmark", "perf-benchmark", "客户端"), ("engines", "inference", "推理服务"), ("gpu", "gpu", "DCGM")):
        configured = bool(observation) if kind == "benchmark" else bool(targets.get(kind))
        series = [sample for sample in samples if sample["metric"].get("job") == job]
        selected = choice(request.query, "instance") if kind == "engines" else None
        if selected:
            series = [sample for sample in series if sample["metric"].get("instance") == selected]
        values = [float(value) for sample in series for _, value in sample.get("values", ())]
        state = (
            "未配置" if not configured else
            "超出 24 小时保留期" if end < int((time() - 86400) * 1000) else
            error if error else
            "无样本" if not values else
            "采集失败" if all(value == 0 for value in values) else
            "部分采集失败" if any(value == 0 for value in values) else "采集正常"
        )
        items.append({"source": label, "state": state, "observed_targets": len(series)})
    items.append({"source": "请求 Trace", "state": "已启用（采样）" if settings.get("trace_enabled") else "未启用", "observed_targets": None})
    return web.json_response({"items": items})


async def diagnostics(request):
    run_id = request.match_info["run_id"]
    service = request.app[SERVICE]
    await service.read(lambda: service.catalog.reader(run_id).run_record(run_id))
    capture = choice(request.query, "capture")
    identity = orjson.dumps(run_id).decode()
    query = '{service_name="perf-nsight",mode="diagnostic"} | json | (benchmark_run_id = ' + identity + ' or diagnostic_run_id = ' + identity + ')'
    query += ' | diagnostic_id = ' + orjson.dumps(capture).decode() if capture else ' | kind = "summary"'
    try:
        async with ClientSession(timeout=ClientTimeout(total=4)) as client:
            payload = await get_json(client, request.app[BACKENDS]["loki"] + "/loki/api/v1/query_range", {
                "query": query, "start": str(int((time() - 86400) * 1e9)),
                "end": str(int(time() * 1e9)), "limit": "1000", "direction": "backward",
            })
        entries = [orjson.loads(line) for stream in payload["data"]["result"] for _, line in stream["values"]]
    except (ClientError, TimeoutError, ValueError, KeyError):
        return web.json_response({"items": [], "state": "无可用数据：Nsight 诊断后端不可达或响应无效"})
    rows = []
    for entry in entries:
        own_run = entry.get("diagnostic_run_id")
        start, end = int(entry["started_unix_ns"]) // 1_000_000, int(entry["finished_unix_ns"]) // 1_000_000
        row = {key: entry.get(key) for key in (
            "diagnostic_id", "benchmark_run_id", "diagnostic_run_id", "host", "nsys_version",
            "report", "kind", "availability", "reason", "artifact_url", "rank", "name",
            "total_ns", "count", "share_percent",
        )}
        row.update(start_ms=start, end_ms=end, association="诊断 Run 未标识" if not own_run else "本 Run 采集" if own_run == run_id else "关联诊断 Run")
        row["artifact_status"] = "外部报告链接（可达性未验证）" if row["artifact_url"] else "报告链接不可用"
        row["capture_url"] = dashboard("perf-run", own_run or run_id, start, end, capture=entry["diagnostic_id"])
        row["diagnostic_url"] = None
        if own_run and own_run != run_id:
            try:
                record = await service.read(lambda: service.catalog.reader(own_run).run_record(own_run))
                row["diagnostic_url"] = dashboard("perf-run", own_run, unix_ms(record.started_at or record.created_at),
                                                  unix_ms(record.finished_at) if record.finished_at else "now", trial="$__all")
            except (web.HTTPNotFound, web.HTTPConflict):
                # Preserve the evidence even when that diagnostic's SQLite is not mounted.
                row["association"] = "关联诊断 Run（结果库未提供）"
                row["capture_url"] = dashboard("perf-run", run_id, start, end, capture=entry["diagnostic_id"])
        rows.append(row)
    return web.json_response({"items": rows, "state": "已导入" if rows else "未找到保留期内的采集记录", "truncated": len(entries) == 1000})


async def annotations(request):
    run_id = request.match_info["run_id"]
    service = request.app[SERVICE]
    run, trials = await service.read(lambda: (service.catalog.reader(run_id).run_record(run_id),
                                             service.catalog.reader(run_id).trials(run_id)))
    selected = choice(request.query, "trial")
    items = []
    for name, start, end in (
        ("Run preparation", run.preparing_at, run.started_at or run.finished_at),
        *((row["name"], row["started_at"], row["finished_at"]) for row in trials if selected is None or row["trial_id"] == selected),
    ):
        if start:
            items.append({"time": unix_ms(start), "timeEnd": unix_ms(end) if end else int(time() * 1000),
                          "text": name, "tags": "trial" if name != "Run preparation" else "preparation"})
    if request.query.get("diagnostics") == "true":
        body = (await diagnostics(request)).body
        assert isinstance(body, (bytes, bytearray))
        captures = orjson.loads(body)
        seen = set()
        for row in captures["items"]:
            key = row["diagnostic_id"], row["start_ms"], row["end_ms"]
            if row["diagnostic_run_id"] == run_id and key not in seen:
                seen.add(key)
                items.append({"time": row["start_ms"], "timeEnd": row["end_ms"],
                              "text": "Nsight " + row["diagnostic_id"], "tags": "diagnostic"})
        _, observation = await service.read(lambda: context(service, run_id))
        if observation.get("settings", {}).get("trace_enabled"):
            start, end = time_range(request.query, run)
            query = '{ resource.service.name = "perf-benchmark" && span.benchmark.run_id = ' + orjson.dumps(run_id).decode()
            if selected:
                query += ' && span.benchmark.trial_id = ' + orjson.dumps(selected).decode()
            try:
                async with ClientSession(timeout=ClientTimeout(total=4)) as client:
                    payload = await get_json(client, request.app[BACKENDS]["tempo"] + "/api/search", {
                        "q": query + " }", "start": start // 1000, "end": end // 1000, "limit": 50,
                    })
                for trace in payload["traces"]:
                    items.append({"time": int(trace["startTimeUnixNano"]) // 1_000_000,
                                  "text": "采样 Trace " + trace["traceID"], "tags": "trace"})
            except (ClientError, TimeoutError, ValueError, KeyError):
                pass  # A diagnostic backend failure cannot erase persisted Trial boundaries.
    return web.json_response({"items": items})


def add_routes(app, prometheus_url, loki_url, tempo_url):
    app[BACKENDS] = {"prometheus": prometheus_url.rstrip("/"), "loki": loki_url.rstrip("/"), "tempo": tempo_url.rstrip("/")}
    app.router.add_get("/api/runs/{run_id}/coverage", coverage)
    app.router.add_get("/api/runs/{run_id}/diagnostics", diagnostics)
    app.router.add_get("/api/runs/{run_id}/annotations", annotations)
