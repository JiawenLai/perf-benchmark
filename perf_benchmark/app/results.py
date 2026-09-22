"""Read-only, bounded ResultReader queries for Grafana. No benchmark execution state."""

import asyncio
from dataclasses import asdict, fields, replace
from datetime import datetime
from pathlib import Path
from threading import Lock
from collections.abc import Mapping
from typing import cast, overload

from perf_benchmark.core.models import thaw_snapshot
from perf_benchmark.pipeline.contracts.saver import SaverPlugin
from perf_benchmark.pipeline.contracts.results import RunRecord
from time import monotonic, time
from urllib.parse import urlencode

from aiohttp import web
import orjson

from perf_benchmark.app.results_statistics import exact_value, result_state, result_summary, statistics_table, window_records
from perf_benchmark.plugins import create_registry
from perf_benchmark.pipeline.registry import StageRegistry


PAGE_SIZE = 50
TERMINAL = {"succeeded", "failed", "cancelled"}
SERVICE = web.AppKey("results", object)


@overload
def unix_ms(value: str) -> int: ...


@overload
def unix_ms(value: None) -> None: ...


def unix_ms(value: str | None) -> int | None:
    return None if value is None else int(datetime.fromisoformat(value).timestamp() * 1000)


def dashboard(uid, run_id, start, end, **variables):
    return "/d/" + uid + "?" + urlencode({
        "var-run": run_id, "from": start, "to": end,
        **{"var-" + name: value for name, value in variables.items() if value is not None},
    }, doseq=True)


def run_view(record: RunRecord):
    row: dict[str, object] = {key: value for key, value in asdict(record).items() if key not in {"error", "counts"}}
    start = unix_ms(record.started_at or record.preparing_at or record.created_at)
    end = unix_ms(record.finished_at)
    row.update(start_ms=start, end_ms=end, duration_s=None if end is None else (end - start) / 1000)
    row.update({key: record.counts.get(key) if record.status in TERMINAL else None
                for key in ("trials", "succeeded_turns", "failed_turns", "cancelled_turns")})
    row["trend_status"] = (
        "超出 24 小时保留期" if end is not None and end < int((time() - 86400) * 1000)
        else "保留期内，见采集覆盖" if end is not None else "运行中，见采集覆盖"
    )
    row["run_url"] = dashboard("perf-run", record.id, start, end if end is not None else "now", trial="$__all")
    return row


class Catalog:
    """An ephemeral location index, rebuilt from SQLite after service restart."""

    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("results root must be a directory")
        self.plugin = cast(SaverPlugin, create_registry().bind("saver", "sqlite", {"path": "unused.db"}).plugin)
        self.lock = Lock()
        self.refreshed = float("-inf")
        self.locations = {}
        self.rows = ()
        self.errors = ()

    def refresh(self):
        with self.lock:
            if monotonic() - self.refreshed < 5:
                return
            locations, rows, errors = {}, [], []
            for path in sorted(self.root.rglob("*")):
                if path.suffix not in {".db", ".sqlite", ".sqlite3"} or not path.is_file():
                    continue
                if not path.resolve().is_relative_to(self.root):
                    continue
                try:
                    reader = self.plugin.open_reader(str(path))
                    for run_id in reader.run_ids():
                        locations.setdefault(run_id, []).append(reader.location)
                        rows.append(run_view(reader.run_record(run_id)))
                except (OSError, ValueError, RuntimeError) as exc:
                    errors.append({"file": str(path.relative_to(self.root)), "error": type(exc).__name__})
                except Exception as exc:
                    # A corrupt/incomplete file cannot hide other Runs. No exception text or credentials.
                    errors.append({"file": str(path.relative_to(self.root)), "error": type(exc).__name__})
            self.locations, self.rows, self.errors = locations, tuple(rows), tuple(errors)
            self.refreshed = monotonic()

    def reader(self, run_id):
        self.refresh()
        paths = self.locations.get(run_id, ())
        if not paths:
            raise web.HTTPNotFound(text="Run not found")
        if len(paths) != 1:
            raise web.HTTPConflict(text="Duplicate Run ID in results root; select a root with unique Runs")
        return self.plugin.open_reader(paths[0])

    def runs(self, query):
        self.refresh()
        search = query.get("search", "").casefold()
        status = choice(query, "status")
        rows = sorted((row for row in self.rows
                       if search in (row["id"] + " " + row["name"]).casefold()
                       and (status is None or row["status"] == status)),
                      key=lambda row: (row["start_ms"], row["id"]), reverse=True)
        page = integer(query, "page", 1, minimum=1)
        start = (page - 1) * PAGE_SIZE
        return {"items": rows[start:start + PAGE_SIZE], "total": len(rows), "page": page,
                "errors": self.errors, "duplicate_run_ids": [key for key, paths in self.locations.items() if len(paths) > 1]}


def choice(query, name):
    value = query.get(name)
    return None if value in (None, "", "all", "$__all", ".*") else value


@overload
def integer(query: Mapping[str, str], name: str, default: int, *, minimum: int = 0) -> int: ...


@overload
def integer(query: Mapping[str, str], name: str, default: None = None, *, minimum: int = 0) -> int | None: ...


def integer(query: Mapping[str, str], name: str, default: int | None = None, *, minimum: int = 0) -> int | None:
    value = query.get(name, default)
    if value is None:
        return None
    try:
        number = int(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if number < minimum or number > 10**15:
        raise ValueError(f"{name} outside supported bounds")
    return number


def time_range(query: Mapping[str, str], run: RunRecord) -> tuple[int, int]:
    start = integer(query, "from", unix_ms(run.started_at or run.preparing_at or run.created_at))
    finished = unix_ms(run.finished_at)
    end = int(time() * 1000) if query.get("to") == "now" else integer(
        query, "to", finished if finished is not None else int(time() * 1000),
    )
    if start > end:
        raise ValueError("time range is reversed")
    return start, end


def metric_rows(metrics):
    return [
        {"metric": name, "statistic": statistic, "value": value,
         "unit": metric.get("statistic_metadata", {}).get(statistic, metric)["unit"],
         "availability": metric.get("statistic_metadata", {}).get(statistic, metric).get("availability"),
         "reason": metric.get("statistic_metadata", {}).get(statistic, metric).get("unavailable_reason"),
         "source": metric.get("statistic_metadata", {}).get(statistic, metric).get("source"),
         "formula_version": metric.get("formula_version")}
        for name, metric in metrics.items() for statistic, value in metric.get("statistics", {}).items()
    ]


def request_timeline(reader, run_id, observation, query, trial, start, end):
    settings = observation.get("settings", {})
    empty = {"items": [], "outputs": [], "coverage": [], "total": 0, "page": 1, "pages": 1}
    detail = query.get("detail") == "1"
    selected = choice(query, "selected_turn")
    if detail and not selected:
        return {**empty, "state": "select_turn"}
    if not settings.get("trace_enabled"):
        return {**empty, "state": "trace_disabled"}
    clock = observation.get("clock")
    if not clock:
        return {**empty, "state": "clock_not_observed"}
    page = integer(query, "timeline_page", 1, minimum=1)
    result = reader.request_page(
        run_id, scope="attempt", trial_id=trial, turn_id=selected if detail else choice(query, "turn_id"),
        status=None if detail else choice(query, "status"),
        from_ms=None if detail else start, to_ms=None if detail else end,
        offset=(page - 1) * PAGE_SIZE, limit=PAGE_SIZE, sampled_only=not detail,
    )
    offset = clock["unix_ns"] - clock["monotonic_ns"]
    items, outputs, coverage = [], [], []
    for row in result["items"]:
        request = row["measurements"]
        stamps = row["output_timestamps_ns"]
        trace = request.get("trace_context")
        sampled = bool(trace and trace["sampled"])
        turn_label = (str(row["turn_ordinal"] + 1) if row["turn_ordinal"] is not None
                      else f'未提交（{row["turn_id"]}）')
        lane = f'Trial {row["trial_ordinal"] + 1} / Session {row["session_ordinal"] + 1} / Turn {turn_label}'
        source_record = None if row["source_order"] is None else row["source_order"] + 1
        source_text = (f'来源记录 #{source_record}' if source_record is not None else '来源记录：未记录')
        for key in ("source_session_id", "source_turn_id"):
            if row[key] is not None:
                source_text += f' · {key}={row[key]}'
        captured = len(stamps)
        truncated = sampled and captured < request["output_event_count"]
        common = {"request": lane, "turn_id": row["turn_id"], "attempt": row["attempt"],
                  "trial_id": row["trial_id"], "session_id": row["session_id"], "status": row["status"],
                  "source_record": source_record, "source_order": row["source_order"],
                  "source_session_id": row["source_session_id"], "source_turn_id": row["source_turn_id"],
                  "trace_id": trace["trace_id"] if trace else None,
                  "detail_url": dashboard("perf-run", run_id, start, end, trial=trial or "$__all",
                                          selected_turn=row["turn_id"], timeline_page=page)}
        tpot = row["metrics"].get("tpot", {})
        tpot_value = tpot.get("statistics", {}).get("value")
        tpot_text = (f'TPOT：{tpot_value:.6g} {tpot["unit"]} / token'
                     if tpot.get("availability") == "available" and tpot_value is not None
                     else 'TPOT：不可用（' + (tpot.get("unavailable_reason") or "未记录") + '）')

        def interval(begin, finish, state):
            if begin is not None and finish is not None and finish > begin:
                items.append({"request": lane,
                              "start": (begin + offset) / 1_000_000,
                              "end": (finish + offset) / 1_000_000,
                              "state": f'{state} · {(finish - begin) / 1_000_000:.6g} ms'
                              f' · Attempt {row["attempt"]}\n{tpot_text}\n{source_text}',
                              "duration_ms": (finish - begin) / 1_000_000})

        streaming_text = request["response_mode"] == "stream" and request["output_kind"] == "text"
        if streaming_text:
            interval(request["started_ns"], request["first_output_ns"], "客户端等待首输出")
        else:
            interval(request["started_ns"], request["response_completed_ns"], "非流式或非文本响应")
        previous = None
        for index, stamp in enumerate(stamps, 1):
            delta = None if previous is None else (stamp - previous) / 1_000_000
            outputs.append({"request": lane, "turn_id": row["turn_id"], "attempt": row["attempt"], "output_index": index,
                            "time": (stamp + offset) / 1_000_000,
                            "timestamp_ns": str(stamp), "interval_ms": delta})
            if streaming_text:
                interval(previous, stamp, f"ITL · 输出 #{index - 1} → #{index}")
            previous = stamp
        if streaming_text and truncated:
            interval(previous or request["first_output_ns"], request["last_output_ns"], "输出细节未保留")
        if streaming_text:
            interval(request["last_output_ns"], request["response_completed_ns"], "等待协议结束")
        if streaming_text and request["first_output_ns"] is None:
            interval(request["started_ns"], request["response_completed_ns"], "未观测到首输出")
        first, last, sent = request["first_output_ns"], request["last_output_ns"], request["started_ns"]
        coverage.append({**common, "captured_outputs": captured,
                         "total_outputs": request["output_event_count"], "truncated": truncated,
                         "output_evidence": ("未创建 Trace" if trace is None else
                                             "未采样：无逐输出细节" if not sampled else
                                             "已采样：细节截断" if truncated else "已采样：细节完整"),
                         "tpot": tpot_value if tpot.get("availability") == "available" else None,
                         "tpot_unit": tpot.get("unit"), "tpot_reason": tpot.get("unavailable_reason"),
                         "first_output_wait_ms": (first - sent) / 1_000_000
                         if streaming_text and first is not None and sent is not None else None,
                         "output_receive_span_ms": (last - first) / 1_000_000
                         if streaming_text and first is not None and last is not None else None,
                         "phase_source": "client_observed" if streaming_text else "non_streaming_or_non_text",
                         "clock_uncertainty_ns": str(clock["uncertainty_ns"])})
    pages = max(1, (result["total"] + PAGE_SIZE - 1) // PAGE_SIZE)
    return {"items": sorted(items, key=lambda item: item["start"]),
            "outputs": outputs, "coverage": coverage,
            "state": "committed_turn_attempts" if detail else "sampled_committed_attempts",
            "sample_rate": settings.get("sample_rate"),
            "total": result["total"], "page": page,
            "pages": pages, "remaining_attempts": detail and page * PAGE_SIZE < result["total"]}


def request_view(row, clock, slow_seconds=10):
    attempt = "attempt" in row
    measurement = row["measurements"]
    request = measurement if attempt else measurement["request"]
    profile = request.get("profile") or {}
    output = {key: row.get(key) for key in (
        "turn_id", "trial_id", "session_id", "status", "ordinal", "attempt", "scenario_passed", "error_origin",
        "estimated_input_tokens", "requested_output_tokens", "reference_output_tokens",
    )}
    output.update({"input_tokens": row["usage"].get("prompt_tokens"),
                   "output_tokens": row["usage"].get("completion_tokens"),
                   "cached_tokens": row["usage"].get("cached_tokens"),
                   "profile": profile, "metrics": metric_rows(row["metrics"])})
    output.update({key: row.get(key) for key in (
        "source_order", "source_session_id", "source_turn_id", "source_branch_id",
    )})
    output["source_record"] = row["source_order"] + 1 if row.get("source_order") is not None else None
    output["request"] = " / ".join(
        f"{label} {row[key] + 1}" if row.get(key) is not None else f"{label} 未提交"
        for label, key in (("Trial", "trial_ordinal"), ("Session", "session_ordinal"), ("Turn", "turn_ordinal"))
    )
    start = (request.get("admitted_ns") or request.get("started_ns")) if attempt else (
        measurement.get("total_started_ns") or measurement["lifecycle"]["started_ns"]
    )
    end = request.get("result_ready_ns") if attempt else measurement["lifecycle"]["completed_ns"]
    for key, stamp in (("start_ms", start), ("end_ms", end)):
        output[key] = (clock["unix_ns"] + stamp - clock["monotonic_ns"]) // 1_000_000 if clock and stamp is not None else (
            unix_ms(row.get("started_at" if key == "start_ms" else "finished_at")) if not attempt else None
        )
    output["clock_source"] = "monotonic_anchor" if clock else "recorded_wall_clock"
    trace = request.get("trace_context")
    output["trace_id"] = trace["trace_id"] if trace else None
    for name in ("ttft", "tpot", "e2e"):
        metric = row["metrics"].get(name, {})
        output[name] = metric.get("statistics", {}).get("value") if metric.get("availability") == "available" else None
        output[name + "_unit"] = metric.get("unit")
        output[name + "_reason"] = metric.get("unavailable_reason")
    if attempt:
        output["diagnostic_focus"] = (
            "失败或取消" if row["status"] in {"failed", "cancelled"} else
            "慢请求" if output["e2e"] is not None and output["e2e"] >= slow_seconds else "上下文"
        )
    eligibility = {} if attempt else {key: measurement.get(key) for key in (
        "eligibility_started_ns", "eligibility_finished_ns", "eligibility_target_ns", "dependency_ready_ns",
    )}
    output["timing"] = [{"event": key, "monotonic_ns": str(value),
                          "unix_ms": (clock["unix_ns"] + value - clock["monotonic_ns"]) // 1_000_000 if clock else None}
                         for key, value in {**request, **eligibility, **{key: row.get(key) for key in ("trigger_ns", "decision_ns", "applied_ns")}}.items()
                         if key.endswith("_ns") and value is not None]
    output["trace_url"] = "/explore?" + urlencode({"left": orjson.dumps({
        "datasource": "tempo", "queries": [{"refId": "A", "queryType": "traceql", "query": output["trace_id"]}],
    }).decode()}) if trace else None
    return output


class ResultsService:
    def __init__(self, root):
        self.catalog = Catalog(root)
        self.slots = asyncio.Semaphore(4)
        self.pending = 0

    async def read(self, operation):
        if self.pending >= 32:
            raise web.HTTPServiceUnavailable(text="Result readers busy; retry later", headers={"Retry-After": "1"})
        self.pending += 1
        try:
            async with self.slots:
                task = asyncio.create_task(asyncio.to_thread(operation))
                try:
                    return await asyncio.shield(task)
                except asyncio.CancelledError:
                    # Do not release a read slot while its SQLite thread is still running.
                    await task
                    raise
        finally:
            self.pending -= 1

    def query(self, run_id, operation, query):
        reader = self.catalog.reader(run_id)
        run = reader.run_record(run_id)
        measurements = reader.measurements(run_id, scope="run", scope_id=run_id)
        observation = measurements.get("observation", {})
        if operation == "evidence":
            return {"evidence": measurements.get("evidence", {}), "trials": [
                {"trial_id": t["trial_id"], "status": t["status"], "execution_status": t.get("execution_status"), "validity": t.get("validity"),
                 "repetition": t.get("repetition"), "preparation": t["metadata"].get("preparation"),
                 "graph_coverage": (t.get("scheduling") or {}).get("graph_coverage", [])} for t in reader.trials(run_id)],
                    "capacity": [asdict(replace(row, definition=cast(Mapping[str, object] | None, thaw_snapshot(row.definition))))
                                 for row in reader.sweep_records(run_id)]}
        if operation == "stages":
            timings = measurements.get("stages")
            items = []
            for stage in StageRegistry.STAGES:
                timing = (timings or {}).get(stage)
                items.append({"stage": stage,
                              "plugin": timing["plugin"] if timing else None,
                              "status": timing["status"] if timing else "not_recorded" if timings is None else "not_started",
                              "start_ms": unix_ms(timing["started_at"]) if timing else None,
                              "end_ms": unix_ms(timing["completed_at"]) if timing else None,
                              "duration_s": timing["duration_s"] if timing else None,
                              "started_ns": str(timing["started_ns"]) if timing else None,
                              "completed_ns": str(timing["completed_ns"]) if timing and timing["completed_ns"] is not None else None})
            return {"items": items, "scope": "run_lifecycle", "overlapping": True,
                    "state": "recorded" if timings is not None else "not_recorded"}
        if operation == "run":
            return {"items": [{**run_view(run), "trace_enabled": observation.get("settings", {}).get("trace_enabled", False),
                               "observation_enabled": bool(observation),
                               "clock": {key: str(value) for key, value in observation.get("clock", {}).items()}}]}
        if operation == "trials":
            return {"items": [{key: row[key] for key in (
                "trial_id", "name", "ordinal", "status", "started_at", "finished_at", "turn_count",
            )} for row in reader.trials(run_id)]}
        trial = choice(query, "trial")
        if trial and trial not in {row["trial_id"] for row in reader.trials(run_id)}:
            raise web.HTTPNotFound(text="Trial not found in Run")
        if operation in {"statistics", "windows", "evidence"}:
            trials = [row for row in reader.trials(run_id) if trial is None or row["trial_id"] == trial]
            if operation == "windows":
                return {"items": window_records(reader, run_id, trials, observation.get("clock"))}
            return statistics_table(reader, run_id, trials, query, run.status)
        if operation == "metrics":
            scopes = [("trial", row["trial_id"], row["name"], row["status"]) for row in reader.trials(run_id)
                      if trial is None or row["trial_id"] == trial]
            if trial is None:
                scopes.insert(0, ("run", run_id, run.name, run.status))
            items = []
            for scope, identity, name, status in scopes:
                items.extend({**row, "scope": scope, "scope_id": identity, "name": name,
                              "state": result_state(run.status)}
                             for row in metric_rows(reader.metric_points(
                                 run_id, scope=scope, scope_id=identity, window=query.get("window", "overall"),
                             )))
            return {"items": items, "state": result_state(run.status), "summary": [result_summary(run.status)]}
        if operation == "groups":
            trials = [trial] if trial else [row["trial_id"] for row in reader.trials(run_id)]
            return {"items": [{**{field.name: getattr(row, field.name) for field in fields(row)
                                   if field.name not in {"dimensions", "statistics", "unavailable_reasons"}},
                               "dimensions": orjson.dumps(dict(row.dimensions)).decode(),
                               "statistics": orjson.dumps(dict(row.statistics)).decode(),
                               "unavailable_reasons": orjson.dumps(dict(row.unavailable_reasons)).decode()}
                              for key in trials for row in reader.grouped_metrics(run_id, key)]}
        if operation == "targets":
            targets = observation.get("settings", {}).get("targets", {})
            return {"items": [{"kind": kind, **target} for kind, group in targets.items() for target in group]}
        start, end = time_range(query, run)
        if operation == "series":
            clock = observation.get("clock")
            if not clock:
                return {"items": [], "state": "clock_not_observed", "truncated": False}
            metric = query.get("metric", "")
            if not metric or len(metric) > 128:
                raise ValueError("metric is required")
            offset = clock["unix_ns"] - clock["monotonic_ns"]
            result = reader.metric_series(run_id, trial_id=trial, metric=metric,
                                          start_ns=start * 1_000_000 - offset, end_ns=end * 1_000_000 - offset)
            if result["total"] > len(result["items"]):
                raise ValueError("time range exceeds 10000 metric points; select a shorter range or one Trial")
            statistics = query.get("statistics", "am,p50,p90,p95,p99,min,max,value").split(",")
            basis = ("响应完成时间；token 总量 / 固定10秒" if metric.startswith("workload_") else
                     "桶内实际在途并发的时间加权值" if metric == "actual_in_flight_concurrency" else
                     "最终 Attempt 开始于桶内的成功 Turn；原始输出事件间隔" if metric == "itl" else
                     "最终 Attempt 开始于桶内的成功 Turn")
            items = [{**{k: v for k, v in row.items() if k not in {"start_ns", "end_ns"}},
                      "start_ns": str(row["start_ns"]), "end_ns": str(row["end_ns"]),
                      "time": (row["start_ns"] + offset) // 1_000_000,
                      "end_time": (row["end_ns"] + offset) // 1_000_000,
                      "value_text": exact_value(row["value"]) if row["value"] is not None else "不可用",
                      "basis": basis, "state": result_state(run.status),
                      "series": metric + " · " + row["scope_id"] + " · " + ("mean" if row["statistic"] == "am" else row["statistic"])}
                     for row in result["items"] if row["statistic"] in statistics]
            return {"items": items, "total": result["total"], "truncated": result["total"] > len(result["items"]),
                    "state": result_state(run.status), "committed_only": True, "bucket_seconds": 10,
                    "summary": [{**result_summary(run.status), "basis": basis,
                                 "interval": "[开始, 结束)", "clock_uncertainty_ns": str(clock["uncertainty_ns"])}]}
        if operation == "timeline":
            result = request_timeline(reader, run_id, observation, query, trial, start, end)
            result["summary"] = [{key: value for key, value in result.items()
                                  if key not in {"items", "outputs", "coverage"}}]
            return result
        offset = integer(query, "offset", 0)
        page_size = integer(query, "page_size", PAGE_SIZE, minimum=1)
        if page_size > 1000:
            raise ValueError("page_size must be at most 1000")
        turn_id = choice(query, "turn_id")
        if operation in {"turn", "attempts"} and not turn_id:
            return {"items": [], "metrics": [], "timings": [], "total": 0,
                    "pagination": [{"total": 0, "offset": offset, "page_size": page_size}], "state": "select_turn"}
        scope = "attempt" if operation == "attempts" else "turn"
        result = reader.request_page(
            run_id, scope=scope, trial_id=trial, turn_id=turn_id, status=choice(query, "status"),
            offset=offset, limit=page_size, session_id=choice(query, "session_id"),
            from_ms=start if operation == "requests" else None, to_ms=end if operation == "requests" else None,
        )
        if operation == "turn" and not result["items"]:
            raise web.HTTPNotFound(text="Committed Turn not found")
        variables = {key: query.get(key, default) for key, default in (
            ("trial", "all"), ("status", "all"), ("turn_id", ""),
            ("request_offset", "0"), ("request_size", "50"),
        )}
        variables["trial"] = trial or "$__all"
        if operation == "requests":
            variables.update(request_offset=offset, request_size=page_size)
        else:
            variables["turn_id"] = ""
        items = []
        previous_ready_ns = None
        previous_attempt = None
        for row in result["items"]:
            item = request_view(row, observation.get("clock"),
                                observation.get("settings", {}).get("slow_seconds", 10))
            if operation == "attempts":
                admitted_ns = row["measurements"].get("admitted_ns")
                gap_ns = (admitted_ns - previous_ready_ns
                          if admitted_ns is not None and previous_ready_ns is not None
                          and previous_attempt == row["attempt"] - 1 else None)
                item["retry_wait_ms"] = gap_ns / 1_000_000 if gap_ns is not None and gap_ns >= 0 else None
                item["retry_wait_state"] = (
                    "已观测" if item["retry_wait_ms"] is not None else
                    "首个 Attempt" if row["attempt"] == 1 else
                    "前一 Attempt 不在本页" if previous_attempt != row["attempt"] - 1 else "时间事实不足"
                )
                item["context_page_state"] = (
                    "仍有 Attempt 未加载" if offset > 0 or offset + len(result["items"]) < result["total"]
                    else "本 Turn 已提交 Attempt 均已加载"
                )
                previous_ready_ns = row["measurements"].get("result_ready_ns")
                previous_attempt = row["attempt"]
            item["detail_url"] = dashboard("perf-run", run_id, start, end, **{
                **variables, "selected_turn": row["turn_id"], "attempt_offset": 0, "output_page": 1,
            })
            items.append(item)
        return {"items": items, "total": result["total"],
                "pagination": [{"total": result["total"], "offset": offset, "page_size": page_size}],
                "metrics": [{"attempt": item["attempt"], **metric} for item in items for metric in item["metrics"]],
                "timings": [{"attempt": item["attempt"], **stamp} for item in items for stamp in item["timing"]],
                "from_ms": start, "to_ms": end, "scope": scope, "committed_only": True}


@web.middleware
async def errors(request, handler):
    try:
        response = await handler(request)
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    response.headers["Cache-Control"] = "no-store"
    return response


async def endpoint(request):
    service = request.app[SERVICE]
    query = dict(request.query)
    if "run_id" not in request.match_info:
        data = await service.read(lambda: service.catalog.runs(query))
    else:
        operation = request.match_info.get("operation", "run")
        if operation not in {"run", "trials", "stages", "metrics", "series", "requests", "turn", "attempts", "groups", "targets", "timeline", "statistics", "windows", "evidence"}:
            raise web.HTTPNotFound()
        data = await service.read(lambda: service.query(request.match_info["run_id"], operation, query))
    return web.Response(body=orjson.dumps(data), content_type="application/json")


async def comparison_endpoint(request):
    from perf_benchmark.app.control import same_origin
    from perf_benchmark.plugins.metrics.standard import StandardMetrics, parse_settings
    same_origin(request)
    payload = await request.json()
    if not isinstance(payload, dict) or set(payload) != {"baseline", "candidate", "specification"}:
        raise ValueError("comparison requires baseline, candidate and specification")
    service = request.app[SERVICE]
    def compare():
        return StandardMetrics(parse_settings({})).compare(service.catalog.reader(payload["baseline"]),
            service.catalog.reader(payload["candidate"]), payload["specification"])
    result = await service.read(compare)
    return web.Response(body=orjson.dumps(result), content_type="application/json")


async def health(request):
    return web.json_response({"status": "ready"})


def create_app(root, *, config_root=None, prometheus_url="http://127.0.0.1:9090", loki_url="http://127.0.0.1:3100", tempo_url="http://127.0.0.1:3200"):
    from perf_benchmark.app.results_observation import add_routes

    app = web.Application(middlewares=[errors], client_max_size=1024)
    app[SERVICE] = ResultsService(root)
    if config_root is not None:
        from perf_benchmark.app.control import add_routes as add_control
        add_control(app, config_root, root)
    app.router.add_post("/api/compare", comparison_endpoint)
    app.router.add_get("/health", health)
    app.router.add_get("/api/runs", endpoint)
    app.router.add_get("/api/runs/{run_id}", endpoint)
    add_routes(app, prometheus_url, loki_url, tempo_url)
    app.router.add_get("/api/runs/{run_id}/{operation}", endpoint)
    return app


def serve(root, host="127.0.0.1", port=8088, **backends):
    web.run_app(create_app(root, **backends), host=host, port=port, access_log=None)
