"""Read external diagnostic backends for Grafana; never derive formal results."""

import asyncio
import base64
from collections import Counter
from time import time, monotonic

from aiohttp import ClientError, ClientResponseError, ClientSession, ClientTimeout, DummyCookieJar, TCPConnector, web
import orjson

from perf_benchmark.integrations.diagnostic_queries import MetricQuery, get_json, read_range_samples, shared_gpu_matchers
from .service import SERVICE
from .projections import DIAGNOSTIC_RETENTION_SECONDS, choice, time_range, unix_ms


BACKENDS = web.AppKey("diagnostic_backends", dict)
CLIENT = web.AppKey("diagnostic_client", ClientSession)


async def diagnostic_client(app):
    async with ClientSession(timeout=ClientTimeout(total=4),
                             connector=TCPConnector(limit=12, limit_per_host=12), cookie_jar=DummyCookieJar()) as client:
        app[CLIENT] = client
        yield


def context(service, run_id):
    reader = service.catalog.reader(run_id)
    values = reader.measurements(run_id, scope="run", scope_id=run_id)
    return reader.run_record(run_id), {**values.get("observation", {}),
                                       "coverage_summary": values.get("observation_summary")}


def shared_gpu_window(run, start, end):
    run_start, run_end = time_range({}, run)
    return max(start, run_start), min(end, run_end, int(time() * 1000))


def shared_gpu_rows(samples, target_ids, start, end):
    """Restrict shared samples by source identity and actual sample time."""
    instances = {}
    rows = []
    for row in samples:
        labels = row["labels"]
        target_id = labels.get("gpu_target_id")
        if labels.get("job") != "gpu-shared" or target_id not in target_ids:
            continue
        points = []
        for point in row["points"]:
            if point["availability"] == "available":
                if not (start <= point["sample_at_ms"] <= end and start <= point["evaluated_at_ms"] <= end):
                    point = {**point, "value": None, "availability": "unavailable", "reason": "outside_window"}
                else:
                    instances.setdefault(target_id, set()).add(labels.get("instance", ""))
            points.append(point)
        rows.append({**row, "points": points})
    for row in rows:
        labels = row["labels"]
        if not labels.get("instance", "").strip() or len(instances.get(labels["gpu_target_id"], ())) > 1:
            row["points"] = [
                {**point, "value": None, "availability": "unavailable", "reason": "invalid_identity"}
                if point["availability"] == "available" else point for point in row["points"]
            ]
    return rows


async def _shared_gpu_coverage(client, backend, target_ids, start, end):
    if start > end:
        return [], None
    step = max(2000, (end - start + 58) // 59)
    first = end - (end - start) // step * step
    try:
        async with asyncio.timeout(4):
            rows = await read_range_samples(
                client, backend, (MetricQuery("up", f"up{{{shared_gpu_matchers(target_ids)}}}"),),
                start_ms=first, end_ms=end, step_ms=step,
            )
        return shared_gpu_rows(rows, target_ids, start, end), None
    except (ClientError, TimeoutError, ValueError, KeyError, TypeError, OverflowError):
        return [], "无可用数据：诊断后端不可达或响应无效"


def _coverage_state(configured, expired, error, values):
    return (
        "未配置" if not configured else
        "超出 7 天诊断保留期" if expired else
        error if error else
        "无样本" if not values else
        "采集失败" if all(value == 0 for value in values) else
        "部分采集失败" if any(value == 0 for value in values) else "采集正常"
    )


async def coverage(request):
    run_id = request.match_info["run_id"]
    run, observation = await request.app[SERVICE].read(lambda: context(request.app[SERVICE], run_id))
    start, end = time_range(request.query, run)
    settings = observation.get("settings", {})
    targets = settings.get("targets", {})
    shared_gpu = targets.get("shared_gpu") or ()
    items = []
    cutoff = int((time() - DIAGNOSTIC_RETENTION_SECONDS) * 1000)
    expired = end < cutoff
    shared_window = shared_gpu_window(run, start, end) if shared_gpu else (start, end)
    shared_expired = shared_window[1] < cutoff
    backend = request.app[BACKENDS]["prometheus"]

    async def run_coverage():
        query = f'up{{benchmark_run_id={orjson.dumps(run_id).decode()},observer_replay="0"}}'
        samples, error = [], None
        export_series, export_error = [], None
        try:
            async with asyncio.timeout(4):
                client = request.app[CLIENT]
                payload = await get_json(client, backend + "/api/v1/query_range", {
                    "query": query, "start": start / 1000, "end": end / 1000,
                    "step": max(2, (end - start) / 200_000),
                })
                samples = payload["data"]["result"]
                if (settings.get("enabled") and settings.get("trace_mode", "benchmark") != "benchmark"
                        and settings.get("trace_export", True) and run.status in {"succeeded", "failed", "cancelled"}):
                    export_query = '{__name__=~"perf_benchmark_trace_(dropped|export_failures)_total",benchmark_run_id=' + orjson.dumps(run_id).decode() + '}'
                    finished = unix_ms(run.finished_at) or end
                    export_end = min(int(time() * 1000), finished + 15_000)
                    export_start = unix_ms(run.started_at or run.created_at) or start
                    try:
                        exported = await get_json(client, backend + "/api/v1/query_range", {
                            "query": export_query, "start": export_start / 1000, "end": export_end / 1000,
                            "step": max(2, (export_end - export_start) / 200_000),
                        })
                        export_series = exported["data"]["result"]
                    except (ClientError, TimeoutError, ValueError, KeyError):
                        export_error = "导出聚合计数不可用"
        except (ClientError, TimeoutError, ValueError, KeyError):
            error = "无可用数据：诊断后端不可达或响应无效"
        return samples, error, export_series, export_error

    samples, error, export_series, export_error = [], None, [], None
    shared_rows, shared_error = [], None
    if observation and not expired:
        if shared_gpu and not shared_expired:
            async with asyncio.TaskGroup() as group:
                run_result = group.create_task(run_coverage())
                shared_result = group.create_task(_shared_gpu_coverage(
                    request.app[CLIENT], backend, shared_gpu, *shared_window,
                ))
            samples, error, export_series, export_error = run_result.result()
            shared_rows, shared_error = shared_result.result()
        else:
            samples, error, export_series, export_error = await run_coverage()
    for kind, job, label in (("benchmark", "perf-benchmark", "客户端"), ("engines", "inference", "推理服务"), ("gpu", "gpu", "DCGM")):
        if kind == "gpu" and shared_gpu:
            available = [(row["labels"]["gpu_target_id"], point["value"]) for row in shared_rows
                         for point in row["points"] if point["availability"] == "available"]
            if any(point["reason"] == "invalid_identity" for row in shared_rows for point in row["points"]):
                shared_error = "设备来源不完整或冲突"
            observed = len({target_id for target_id, _ in available})
            state = _coverage_state(True, shared_expired, shared_error, [value for _, value in available])
            if state == "采集正常" and observed < len(shared_gpu):
                state = "部分目标无样本"
            items.append({"source": label, "scope": "shared_device", "state": state,
                          "observed_targets": observed})
            continue
        configured = bool(observation) if kind == "benchmark" else bool(targets.get(kind))
        series = [sample for sample in samples if sample["metric"].get("job") == job]
        selected = choice(request.query, "instance") if kind == "engines" else None
        if selected:
            series = [sample for sample in series if sample["metric"].get("instance") == selected]
        values = [float(value) for sample in series for _, value in sample.get("values", ())]
        state = _coverage_state(configured, expired, error, values)
        items.append({"source": label, "state": state, "observed_targets": len(series)})
    try:
        drops = sum(float(series["values"][-1][1]) for series in export_series
                    if series["metric"].get("__name__") == "perf_benchmark_trace_dropped_total" and series.get("values"))
        failures = sum(float(series["values"][-1][1]) for series in export_series
                       if series["metric"].get("__name__") == "perf_benchmark_trace_export_failures_total" and series.get("values"))
    except (KeyError, IndexError, TypeError, ValueError):
        export_series, drops, failures = [], 0.0, 0.0
        export_error = "导出计数响应无效"
    trace_mode = settings.get("trace_mode", "benchmark")
    tracing = settings.get("enabled") and trace_mode != "benchmark"
    trace_export = settings.get("trace_export", True)
    export_state = (
        "未启用" if not tracing else
        "导出关闭（开销校准）" if not trace_export else
        "运行中：未查询聚合计数" if run.status not in {"succeeded", "failed", "cancelled"} else
        "超出保留期" if end < int((time() - DIAGNOSTIC_RETENTION_SECONDS) * 1000) else
        export_error or error or ("已取得聚合计数" if export_series else "未取得导出计数样本")
    )
    mode_label = {"benchmark": "Benchmark：仅正式结果", "observe": "Observe：采样", "debug": "Debug：全采样及有界输出事件"}[trace_mode]
    items.append({"source": "请求 Trace", "state": mode_label if settings.get("enabled") else "Observation 未启用",
                  "trace_mode": trace_mode, "trace_export": trace_export,
                  "observed_targets": None, "export_scope": "Run 聚合，不能归因单个请求",
                  "export_state": export_state, "dropped_spans": drops if export_series else None,
                  "export_failures": failures if export_series else None})
    return web.json_response({"items": items, "diagnostic_summary": observation.get("coverage_summary")})


def _otel_id(value, size=8):
    if not value:
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, base64.binascii.Error):
        return None
    return raw.hex() if len(raw) == size else None


async def server_trace_evidence(request):
    run_id = request.match_info["run_id"]
    turn_id = choice(request.query, "turn_id")
    if not turn_id:
        return web.json_response({"items": [{"state": "请选择 Turn"}]})
    service = request.app[SERVICE]
    def read():
        reader = service.catalog.reader(run_id)
        run = reader.run_record(run_id)
        observation = reader.measurements(run_id, scope="run", scope_id=run_id).get("observation", {})
        page = reader.request_page(run_id, scope="attempt", turn_id=turn_id, limit=1000)
        return run, observation, page
    run, observation, page = await service.read(read)
    state = {"turn_id": turn_id, "trace_id": None, "server_spans": None,
             "service_internal_spans": None, "service_other_spans": None,
             "linked_service_spans_by_kind": None, "unattributed_linked_spans": None,
             "services": None, "scope": "Tempo 诊断，不改变 SQLite 正式结果"}
    if page["total"] == 0:
        state["state"] = "未找到已提交 Attempt"
        return web.json_response({"items": [state]})
    settings = observation.get("settings", {})
    if not settings.get("enabled") or settings.get("trace_mode", "benchmark") == "benchmark":
        state["state"] = "Trace 未启用"
        return web.json_response({"items": [state]})
    if not settings.get("trace_export", True):
        state["state"] = "Trace 导出关闭（开销校准）"
        return web.json_response({"items": [state]})
    contexts = [row["measurements"].get("trace_context") for row in page["items"]]
    contexts = [value for value in contexts if value]
    if not contexts:
        state["state"] = "未取得客户端 Trace 身份"
        return web.json_response({"items": [state]})
    trace_ids = {value["trace_id"] for value in contexts}
    if len(trace_ids) != 1:
        state["state"] = "同一 Turn 的 Trace 身份不一致"
        return web.json_response({"items": [state]})
    state["trace_id"] = trace_id = next(iter(trace_ids))
    if page["total"] > len(page["items"]):
        state["state"] = "Attempt 超出单次查询上限，父子关系未验证"
        return web.json_response({"items": [state]})
    if run.status not in {"succeeded", "failed", "cancelled"}:
        state["state"] = "运行中：未查询服务端证据"
        return web.json_response({"items": [state]})
    try:
        async with asyncio.timeout(4):
            client = request.app[CLIENT]
            payload = await get_json(client, request.app[BACKENDS]["tempo"] + "/api/v2/traces/" + trace_id, {})
    except ClientResponseError as exc:
        state["state"] = "未取得服务端证据" if exc.status == 404 else "Tempo 查询失败"
        return web.json_response({"items": [state]})
    except (ClientError, TimeoutError, ValueError):
        state["state"] = "Tempo 不可达或响应无效"
        return web.json_response({"items": [state]})
    try:
        spans = {}
        kind_names = ("SPAN_KIND_UNSPECIFIED", "SPAN_KIND_INTERNAL", "SPAN_KIND_SERVER",
                      "SPAN_KIND_CLIENT", "SPAN_KIND_PRODUCER", "SPAN_KIND_CONSUMER")
        for resource in payload["trace"]["resourceSpans"]:
            attributes = {item["key"]: item["value"].get("stringValue") for item in resource["resource"]["attributes"]}
            name = attributes.get("service.name")
            if name is not None and not isinstance(name, str):
                raise ValueError("invalid service identity")
            for scope in resource["scopeSpans"]:
                for span in scope["spans"]:
                    if not isinstance(span, dict):
                        raise ValueError("invalid Span")
                    kind = span.get("kind", 0)
                    if type(kind) is int and 0 <= kind < len(kind_names):
                        kind = kind_names[kind]
                    elif not isinstance(kind, str) or kind not in kind_names:
                        raise ValueError("invalid SpanKind")
                    if _otel_id(span.get("traceId"), 16) != trace_id:
                        continue
                    span_id = _otel_id(span["spanId"])
                    value = (_otel_id(span.get("parentSpanId")), name, kind)
                    if span_id in spans and spans[span_id] != value:
                        raise ValueError("conflicting Span identity")
                    if span_id is not None:
                        spans[span_id] = value
        linked = {value["span_id"] for value in contexts}
        remaining = [(identity, *value) for identity, value in spans.items()]
        found = []
        unattributed = 0
        while remaining:
            next_remaining = []
            for span_id, parent_id, name, kind in remaining:
                if span_id is not None and parent_id is not None and parent_id in linked:
                    linked.add(span_id)
                    if name is None or not name.strip():
                        unattributed += 1
                    elif name != "perf-benchmark":
                        found.append((name, kind))
                else:
                    next_remaining.append((span_id, parent_id, name, kind))
            if len(next_remaining) == len(remaining):
                break
            remaining = next_remaining
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        state["state"] = "Tempo Trace 响应无效"
        return web.json_response({"items": [state]})
    kinds = Counter(kind for _, kind in found)
    servers, internal = kinds["SPAN_KIND_SERVER"], kinds["SPAN_KIND_INTERNAL"]
    state.update(state="已取得服务端 Span" if servers else
                 "已取得关联服务内部 Span，未取得 SERVER Span" if internal else
                 "已取得关联外部服务 Span，未取得 SERVER 或 INTERNAL Span" if found else
                 "关联 Span 的服务身份未知" if unattributed else "未取得服务端证据",
                 server_spans=servers, service_internal_spans=internal,
                 service_other_spans=len(found) - servers - internal,
                 linked_service_spans_by_kind=dict(kinds), unattributed_linked_spans=unattributed,
                 services=", ".join(sorted({name for name, _ in found})) if found else None)
    return web.json_response({"items": [state]})


async def annotations(request):
    deadline = monotonic() + 4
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
    async def trace_annotations():
        _, observation = await service.read(lambda: context(service, run_id))
        settings = observation.get("settings", {})
        if (settings.get("enabled") and settings.get("trace_mode", "benchmark") != "benchmark"
                and settings.get("trace_export", True)):
            start, end = time_range(request.query, run)
            query = '{ resource.service.name = "perf-benchmark" && span.benchmark.run_id = ' + orjson.dumps(run_id).decode()
            if selected:
                query += ' && span.benchmark.trial_id = ' + orjson.dumps(selected).decode()
            try:
                async with asyncio.timeout(max(.001, deadline - monotonic())):
                    client = request.app[CLIENT]
                    payload = await get_json(client, request.app[BACKENDS]["tempo"] + "/api/search", {
                        "q": query + " }", "start": start // 1000, "end": end // 1000, "limit": 50,
                    })
                for trace in payload["traces"]:
                    items.append({"time": int(trace["startTimeUnixNano"]) // 1_000_000,
                                  "text": "采样 Trace " + trace["traceID"], "tags": "trace"})
            except (ClientError, TimeoutError, ValueError, KeyError):
                pass  # A diagnostic backend failure cannot erase persisted Trial boundaries.
    if request.query.get("diagnostics") == "true":
        try:
            async with asyncio.timeout(max(.001, deadline - monotonic())):
                await trace_annotations()
        except TimeoutError:
            pass  # External diagnostics cannot erase the persisted Run/Trial boundaries.
    return web.json_response({"items": items})


def add_routes(app, prometheus_url, tempo_url):
    from .monitor import monitor
    app[BACKENDS] = {"prometheus": prometheus_url.rstrip("/"), "tempo": tempo_url.rstrip("/")}
    app.cleanup_ctx.append(diagnostic_client)
    app.router.add_get("/api/runs/{run_id}/coverage", coverage)
    app.router.add_get("/api/runs/{run_id}/server-evidence", server_trace_evidence)
    app.router.add_get("/api/runs/{run_id}/annotations", annotations)
    app.router.add_get("/api/runs/{run_id}/monitor", monitor)


async def enrich_timeline(request, result):
    """Fetch only selected sampled diagnostic events, with four bounded requests."""
    offset = int(result.pop('clock_offset_ns', '0'))
    coverage = result.get('coverage', [])
    by_trace = {}
    for row in coverage:
        if row.get('trace_id') and row['output_evidence'] == '未获得或已过期':
            by_trace.setdefault(row['trace_id'], []).append(row)
    deadline = monotonic() + 4
    if by_trace:
        client = request.app[CLIENT]
        async def fetch(identity):
            try:
                async with asyncio.timeout(max(.001, deadline - monotonic())):
                    payload = await get_json(client, request.app[BACKENDS]['tempo'] + '/api/v2/traces/' + identity, {})
                spans = [span for resource in payload['trace']['resourceSpans']
                         for scope in resource['scopeSpans'] for span in scope['spans']]
                return identity, spans, None
            except ClientResponseError as exc:
                return identity, [], '未获得或已过期' if exc.status == 404 else '后端不可达'
            except (ClientError, TimeoutError, ValueError, KeyError, TypeError):
                return identity, [], '后端不可达'
        identities = list(by_trace)
        for start in range(0, len(identities), 4):
            batch = identities[start:start+4]
            tasks = [asyncio.create_task(fetch(identity)) for identity in batch] if monotonic() < deadline else []
            try:
                replies = (await asyncio.gather(*tasks) if tasks else [(identity, [], '后端不可达') for identity in batch])
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            for identity, spans, error in replies:
                for row in by_trace[identity]:
                    row['output_evidence'] = error or '未获得或已过期'
                    for span in spans:
                        if span.get('name') != 'benchmark.output_events' or _otel_id(span.get('parentSpanId')) != row['attempt_span_id']:
                            continue
                        try:
                            attrs = {a['key']: next(iter(a['value'].values())) for a in span['attributes']}
                            if attrs.get('benchmark.turn_id') != row['turn_id'] or int(attrs['benchmark.attempt']) != row['attempt']:
                                continue
                            events = span.get('events', [])
                            if not 0 < len(events) <= 512 or any(e['name'] != 'output.event' for e in events):
                                raise ValueError('invalid output events')
                            stamps = [int(e['timeUnixNano']) - offset for e in events]
                            if stamps != sorted(stamps) or len(stamps) != int(attrs['benchmark.captured_outputs']):
                                raise ValueError('invalid output event order')
                            truncated = attrs['benchmark.outputs_truncated']
                            if (type(truncated) is not bool or int(attrs['benchmark.output_event_count']) != row['total_outputs']
                                    or truncated != (len(stamps) < row['total_outputs'])):
                                raise ValueError('invalid output coverage')
                            row.update(captured_outputs=len(stamps), truncated=truncated,
                                       output_evidence='已截断' if truncated else '可用')
                            missing = [item for item in result['items'] if item['turn_id'] == row['turn_id']
                                       and item['attempt'] == row['attempt'] and item['phase'] == 'output_receive']
                            for item in missing:
                                result['items'].remove(item)
                                tail = (stamps[-1] + offset) / 1_000_000
                                if truncated and item['end'] > tail:
                                    result['items'].append({**item, 'start': tail,
                                        'id': f"{row['turn_id']}:{row['attempt']}:output_unobserved",
                                        'phase': 'output_unobserved', 'label': '输出细节已截断',
                                        'duration_ms': item['end'] - tail, 'state': '输出细节已截断'})
                            for i, stamp in enumerate(stamps):
                                delta = None if i == 0 else (stamp-stamps[i-1])/1_000_000
                                result['outputs'].append({'request':row['request'],'turn_id':row['turn_id'],
                                    'attempt':row['attempt'],'output_index':i+1,'timestamp_ns':str(stamp),
                                    'time':(stamp+offset)/1_000_000,'interval_ms':delta})
                                if delta is not None and delta > 0 and row['phase_source'] == 'client_observed':
                                    result['items'].append({'id': f"{row['turn_id']}:{row['attempt']}:output:{i}",
                                        'turn_id': row['turn_id'], 'attempt': row['attempt'], 'status': row['status'],
                                        'phase': 'output_interval', 'source': 'diagnostic_trace',
                                        'label': f'输出 #{i} → #{i+1}（诊断间隔）',
                                        'request':row['request'],'start':(stamps[i-1]+offset)/1_000_000,
                                        'end':(stamp+offset)/1_000_000,'duration_ms':delta,
                                        'state':f'输出间隔 · 输出 #{i} → #{i+1} · 诊断采样'})
                        except (KeyError, TypeError, ValueError, IndexError):
                            row['output_evidence'] = '后端响应无效'
                        break
    result['items'].sort(key=lambda item: item['start'])
