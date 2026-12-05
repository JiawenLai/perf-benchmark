"""Read-only per-Run result query projections."""

from collections.abc import Mapping
from dataclasses import asdict, fields, replace
from time import time_ns
from typing import cast

from aiohttp import web
import orjson
from perf_benchmark.core.models import thaw_snapshot
from perf_benchmark.pipeline.registry import StageRegistry
from .projections import PAGE_SIZE, choice, dashboard, integer, metric_rows, request_timeline, request_view, run_view, time_range, unix_ms
from .statistics import exact_value, result_state, result_summary, statistics_table, window_records
from .projections import load_schedule

def query_run(reader, run_id, operation, query):
    if operation in {"inspection-summary", "inspections"}:
        trial = choice(query, "trial")
        allowed = {"trial"} if operation == "inspection-summary" else {"trial", "offset", "limit"}
        if set(query) - allowed:
            raise ValueError("unknown inspection query parameter")
        if operation == "inspection-summary":
            row = reader.inspection_summary(run_id, trial_id=trial)
            # Infinity's Stat fields are numeric. Codes exist only in the three
            # display columns, preserving null vs measured zero in the counts.
            for name in ("issue", "auto", "review"):
                count = row[name + "_count"]
                if row["availability"] == "disabled":
                    display = -2
                elif count is not None:
                    display = count
                else:
                    display = {"waiting": -1, "no_auto_decisions": -4}.get(row["availability"], -3)
                row[name + "_stat"] = display
            return {"items": [row]}
        return reader.inspection_page(run_id, trial_id=trial,
                                      offset=integer(query, "offset", 0), limit=integer(query, "limit", 50))
    if operation == "request-top" and set(query) - {"trial", "from", "to"}:
        raise ValueError("request-top accepts only trial/from/to")
    run = reader.run_record(run_id)
    measurements = reader.measurements(run_id, scope="run", scope_id=run_id)
    observation = measurements.get("observation", {})
    if operation == "response-quality":
        if set(query) - {"trial"}:
            raise ValueError("response-quality accepts only trial")
        trial_id = choice(query, "trial")
        if trial_id and trial_id not in {row["trial_id"] for row in reader.trials(run_id)}:
            raise web.HTTPNotFound(text="Trial not found in Run")
        config = measurements.get("response_quality", {})
        enabled = config.get("enabled") is True
        return {"enabled": enabled, "phase": (
                    measurements.get("response_quality_state", {}).get("phase", "pending") if enabled else "disabled"),
                "quality_state": measurements.get("response_quality_state", {}) if enabled else {},
                "items": [asdict(item) for item in reader.quality_summary(run_id, trial_id=trial_id)] if enabled else [],
                "committed_only": True}
    if operation == "response-quality-details":
        if set(query) - {"trial", "turn_id", "attempt_no", "checker_id", "status", "offset", "page_size"}:
            raise ValueError("response-quality-details has unsupported filters")
        trial_id = choice(query, "trial")
        if trial_id and trial_id not in {row["trial_id"] for row in reader.trials(run_id)}:
            raise web.HTTPNotFound(text="Trial not found in Run")
        offset = integer(query, "offset", 0)
        page_size = integer(query, "page_size", PAGE_SIZE, minimum=1)
        if page_size > 1000:
            raise ValueError("page_size must be at most 1000")
        attempt_no = integer(query, "attempt_no", 0) if "attempt_no" in query else None
        if attempt_no == 0:
            raise ValueError("attempt_no must be positive")
        result = reader.quality_page(run_id, trial_id=trial_id, turn_id=choice(query, "turn_id"),
            attempt_no=attempt_no, checker_id=choice(query, "checker_id"), status=choice(query, "status"),
            offset=offset, limit=page_size)
        return {**result, "pagination": [{"total": result["total"], "offset": offset, "page_size": page_size}],
                "committed_only": True}
    if operation == "evidence":
        trials = []
        for trial in reader.trials(run_id, include_diagnostics=True):
            item = {
                "trial_id": trial["trial_id"], "status": trial["status"], "execution_status": trial.get("execution_status"),
                "validity": trial.get("validity"), "repetition": trial.get("repetition"),
                "load_profile": trial.get("load_profile"), "scheduling": trial.get("scheduling"),
                "preparation": trial["metadata"].get("preparation"),
                "graph_coverage": (trial.get("scheduling") or {}).get("graph_coverage", []),
            }
            prefix_cache = trial.get("diagnostics", {}).get("prefix_cache")
            if prefix_cache is not None:
                item["prefix_cache"] = prefix_cache
            trials.append(item)
        return {"evidence": measurements.get("evidence", {}), "trials": trials,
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
        return {"items": items, "scope": "run_lifecycle", "overlapping": True, "observed_at_ms": time_ns() // 1_000_000,
                "state": "recorded" if timings is not None else "not_recorded"}
    if operation == "run":
        settings = observation.get("settings", {})
        return {"items": [{**run_view(run), "trace_mode": settings.get("trace_mode", "benchmark"),
                           "trace_export": settings.get("trace_export", True),
                           "observation_enabled": settings.get("enabled", False),
                           "monitoring_target_kinds": [kind for kind, targets in settings.get("targets", {}).items() if targets],
                           "response_inspector_enabled": measurements.get("response_inspector", {}).get("enabled") is True,
                           "response_quality_enabled": measurements.get("response_quality", {}).get("enabled") is True,
                           "clock": {key: str(value) for key, value in observation.get("clock", {}).items()}}]}
    if operation == "trials":
        return {"items": [{**{key: row[key] for key in (
            "trial_id", "name", "ordinal", "status", "started_at", "finished_at", "turn_count",
            "load_profile", "resource_limits", "comparison", "repetition", "validity", "execution_status",
        )}, "load_schedule": load_schedule(reader, run_id, row, observation.get("clock"))}
                          for row in reader.trials(run_id)]}
    trial = choice(query, "trial")
    if trial and trial not in {row["trial_id"] for row in reader.trials(run_id)}:
        raise web.HTTPNotFound(text="Trial not found in Run")
    if operation == "comparison-options":
        from perf_benchmark.plugins.metrics.standard.comparison import comparison_conditions

        if set(query) - {"trial", "window"}:
            raise ValueError("comparison-options accepts only trial/window")
        scope, identity = ("trial", trial) if trial else ("run", run_id)
        windows = reader.metric_windows(run_id, scope=scope, scope_id=identity)
        conditions = comparison_conditions(measurements.get("evidence", {}), reader.trials(run_id), trial)
        return {"items": [{key: row[key] for key in ("metric", "statistic", "unit", "availability", "reason")}
                          for row in metric_rows(reader.metric_points(
                              run_id, scope=scope, scope_id=identity, window=query.get("window", "overall")))],
                "windows": [{key: row[key] for key in ("window", "availability", "unavailable_reason")}
                            for row in windows if not row["window"].startswith("timeline:")],
                "conditions": [{"name": name, "status": entry["status"]} for name, entry in sorted(conditions.items())]}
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
        window = query.get("window", "overall")
        state = result_state(run.status)
        items = []
        for scope, identity, name, _ in scopes:
            items.extend({**row, "scope": scope, "scope_id": identity, "name": name,
                          "state": state}
                         for row in metric_rows(reader.metric_points(
                             run_id, scope=scope, scope_id=identity, window=window,
                         )))
        preview = False
        if query.get("preview") == "scene" and trial and window == "overall" and state == "in_progress":
            from perf_benchmark.plugins.metrics.standard.scene import SCENE_METRICS, scene_overview

            formal = {(row["metric"], row["statistic"]) for row in items}
            if not formal.issuperset(SCENE_METRICS.items()):
                live = scene_overview(reader.iter_turn_metric_samples(run_id, trial))
                if live:
                    # Saver can commit the overall report in several batches. Keep
                    # the five cards on the same snapshot until all are formal.
                    preview = True
                    items = [{**row, "scope": "trial", "scope_id": trial, "name": scopes[0][2], "state": state}
                             for row in live]
        result = {"items": items, "state": state, "summary": [result_summary(run.status)]}
        if preview:
            result["preview"] = True
        return result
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
        items = [{"kind": kind, **target}
                 for kind, group in targets.items() if kind != "shared_gpu" for target in group]
        items.extend({"kind": "gpu", "scope": "shared_device", "gpu_target_id": target_id}
                     for target_id in targets.get("shared_gpu", ()))
        return {"items": items}
    start, end = time_range(query, run)
    if operation == "series":
        clock = observation.get("clock")
        if not clock:
            return {"items": [], "state": "clock_not_observed", "truncated": False}
        metric = query.get("metric", "")
        if not metric or len(metric) > 128:
            raise ValueError("metric is required")
        offset = clock["unix_ns"] - clock["monotonic_ns"]
        statistics = tuple(dict.fromkeys(query.get("statistics", "am,p50,p90,p95,p99,min,max,value").split(",")))
        if (not statistics or len(statistics) > 32 or
                any(not value or len(value) > 64 or not value.replace("_", "").isalnum() for value in statistics)):
            raise ValueError("invalid statistics selection")
        result = reader.metric_series(run_id, trial_id=trial, metric=metric,
                                      start_ns=start * 1_000_000 - offset, end_ns=end * 1_000_000 - offset,
                                      statistics=statistics, limit=80000)
        if result["total"] > len(result["items"]):
            raise ValueError("time range exceeds 80000 metric points; select a shorter range, fewer statistics or one Trial")
        basis = ("最终 Turn 已观测响应完成计数 / 固定10秒；缺失响应时钟的领域终态不计入" if metric == "completed_rps" else
                 "最终 Turn 对应事件计数 / 固定10秒" if metric in {"offered_rps", "admitted_rps"} else
                 "已提交最终 Turn 的客户端首输出边界时间加权占用，可能回填；不是 GPU 阶段" if metric in {"pre_output_concurrency", "output_concurrency"} else
                 "响应完成时间；token 总量 / 固定10秒" if metric.startswith("workload_") else
                 "桶内实际在途并发的时间加权值" if metric == "actual_in_flight_concurrency" else
                 "桶内 Session offered_ns 到达间隔：(n-1) / (max-min)，时间以秒计" if metric == "actual_session_rate" else
                 "最终 Attempt 开始于桶内的成功 Turn；原始输出事件间隔" if metric == "itl" else
                 "最终 Attempt 开始于桶内的成功 Turn")
        items = [{**{k: v for k, v in row.items() if k not in {"start_ns", "end_ns"}},
                  "start_ns": str(row["start_ns"]), "end_ns": str(row["end_ns"]),
                  "time": (row["start_ns"] + offset) // 1_000_000,
                  "end_time": (row["end_ns"] + offset) // 1_000_000,
                  "value_text": exact_value(row["value"]) if row["value"] is not None else "不可用",
                  "basis": basis, "state": result_state(run.status),
                  "series": metric + " · " + row["scope_id"] + " · " + ("mean" if row["statistic"] == "am" else row["statistic"])}
                 for row in result["items"]]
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
    if operation == "request-top":
        offset, page_size = 0, 5
    if page_size > 1000:
        raise ValueError("page_size must be at most 1000")
    turn_id = choice(query, "turn_id")
    if operation in {"turn", "attempts"} and not turn_id:
        return {"items": [], "metrics": [], "timings": [], "total": 0,
                "pagination": [{"total": 0, "offset": offset, "page_size": page_size}], "state": "select_turn"}
    scope = "attempt" if operation == "attempts" else "turn"
    result = reader.request_page(
        run_id, scope=scope, trial_id=trial, turn_id=turn_id, status=choice(query, "status"),
        offset=0 if operation == "request-top" else offset, limit=5 if operation == "request-top" else page_size,
        session_id=choice(query, "session_id"), detail=operation not in {"requests", "request-top"},
        from_ms=start if operation in {"requests", "request-top"} else None,
        to_ms=end if operation in {"requests", "request-top"} else None,
        **({"order_by": "e2e_desc"} if operation == "request-top" else {}),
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
