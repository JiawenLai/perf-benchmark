"""Presentation projections over persisted result and diagnostic facts."""

from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime
from math import isfinite
import re
from time import time
from typing import overload
from urllib.parse import urlencode

import orjson
from perf_benchmark.pipeline.contracts.results import RunRecord
from ..redaction import DIAGNOSTIC_CAUSES, DIAGNOSTIC_EXCEPTION_TYPES, diagnostic_cause

PAGE_SIZE = 50
TERMINAL = {"succeeded", "failed", "cancelled"}
DIAGNOSTIC_RETENTION_SECONDS = 7 * 24 * 3600

_REQUEST_ERRORS = {
    "TransportError": "请求传输失败。",
    "TimeoutError": "请求超时。",
    "InvalidConnectionScope": "请求连接范围无效。",
    "InvalidRequest": "请求构造失败。",
    "IncompleteResponse": "响应在协议要求的结束标记之前中断。",
    "ProtocolError": "响应不符合所选协议。",
    "ResponseIncomplete": "服务端报告响应未完成。",
    "ResponseFailed": "服务端报告响应失败。",
    "scenario expectation not met": "请求结果未满足场景预期。",
}
_EXCEPTION_REASONS = {
    "PluginNotFound": "场景指定的插件尚未注册。",
    "HookNotFound": "场景指定的 Hook 尚未注册。",
    "PreparationFailed": "正式发压前的服务准备失败。",
    "ResultArchiveError": "正式结果归档失败。",
    "YAMLError": "场景 YAML 解析失败。",
    "FileNotFoundError": "找不到所需的文件或目录。",
    "PermissionError": "操作系统拒绝访问所需资源。",
    "ConnectionRefusedError": "目标服务拒绝连接。",
}
UNSPECIFIED_RUN_FAILURE = "正式结果未记录可展示的具体原因。"


def _exception_reason(kind, cause):
    if not isinstance(kind, str) or kind not in DIAGNOSTIC_EXCEPTION_TYPES:
        return None
    label = DIAGNOSTIC_CAUSES.get(cause) if isinstance(cause, str) else None
    return label or _EXCEPTION_REASONS.get(kind) or f"记录的异常类型为 {kind}。"


def _formal_failure(record):
    error = record.error if isinstance(record.error, str) else ""
    if error in _REQUEST_ERRORS:
        return _REQUEST_ERRORS[error]
    if match := re.fullmatch(r"HTTP ([45][0-9]{2}): upstream request rejected", error):
        return f"服务端返回 HTTP {match[1]}，请求失败。"
    if match := re.fullmatch(r"PreparationFailed: (cache )?warmup request [0-9]+ failed: HTTP ([0-9]{3})", error):
        return f"{'缓存预热' if match[1] else '服务预热'}请求失败，HTTP {match[2]}。"
    kind, _, message = error.partition(":")
    if reason := _exception_reason(kind, diagnostic_cause(kind, message.strip())):
        return reason
    count = record.counts.get("failed_turns")
    if type(count) is int and count > 0:
        return f"记录了 {count} 个失败请求，未记录可展示的具体原因。"
    return UNSPECIFIED_RUN_FAILURE


def registration_failure(record, result_status=None):
    """Project durable admission facts even when request details and logs have expired."""
    if record["status"] != "failed":
        return None
    if record.get("launch_error") == "无法启动压测进程。":
        reason = "无法启动压测进程。"
    elif record.get("interrupted") is True:
        reason = ("任务进程已中断，留下部分正式结果。" if result_status else "任务进程已中断，未生成可读的正式结果。")
    elif result_status is None:
        reason = "任务结束时没有可读的正式结果。"
    elif result_status in TERMINAL:
        reason = "已记录正式结果，任务进程异常退出。"
    else:
        reason = "任务进程退出时只写入了部分正式结果。"
    if extra := _exception_reason(record.get("diagnostic_exception"), record.get("diagnostic_cause")):
        reason += extra
    code = record.get("exit_code")
    if type(code) is int and -255 <= code <= 255:
        reason += f"进程退出码 {code}。"
    return reason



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
    row["failure_reason"] = _formal_failure(record) if record.status == "failed" else None
    row.update({key: record.counts.get(key) if record.status in TERMINAL else None
                for key in ("trials", "succeeded_turns", "failed_turns", "cancelled_turns")})
    row["trend_status"] = (
        "超出 7 天诊断保留期" if end is not None and end < int((time() - DIAGNOSTIC_RETENTION_SECONDS) * 1000)
        else "保留期内，见采集覆盖" if end is not None else "运行中，见采集覆盖"
    )
    row["run_url"] = dashboard("perf-run", record.id, start, end if end is not None else "now", trial="$__all")
    return row


def cache_warmup_summary(metadata, *, chinese=False):
    """Render the allowlisted warmup facts for result reports."""
    preparation = metadata.get("preparation")
    warmup = preparation.get("cache_warmup") if isinstance(preparation, Mapping) else None
    if not isinstance(warmup, Mapping):
        return None
    source, status, scope = (warmup.get(key) for key in ("source", "status", "target_scope"))
    if source not in ("first_turns", "token_prefix", "dataset") or status not in (
        "not_started", "completed", "failed", "cancelled",
    ) or scope != "initial_cycle_0":
        return None

    def count(key):
        value = warmup.get(key)
        return str(value) if type(value) is int else "未知" if chinese else "unknown"

    selected = count("selected_sessions")
    succeeded, attempted, planned = (count(key) for key in (
        "succeeded_requests", "attempted_requests", "planned_requests",
    ))
    prefix = count("prefix_tokens")
    if chinese:
        details = [f"{source} · {status} · {scope}", f"选定会话 {selected}",
                   f"成功 {succeeded} / 尝试 {attempted} / 计划 {planned}"]
        if source == "token_prefix":
            details.append(f"前缀 {prefix} token")
        details.extend(_warmup_costs(preparation, warmup, chinese=True))
        details.extend(("实际副本未验证", "后端未验证", "冷启动理论命中率不适用"))
    else:
        details = [f"{source} · {status} · {scope}", f"{selected} selected sessions",
                   f"{succeeded} succeeded / {attempted} attempted / {planned} planned"]
        if source == "token_prefix":
            details.append(f"{prefix} prefix tokens")
        details.extend(_warmup_costs(preparation, warmup, chinese=False))
        details.extend(("actual replica unverified", "backend unverified", "cold-start theoretical hit rate does not apply"))
    return " · ".join(details)


def _warmup_costs(preparation, warmup, *, chinese):
    """Keep reported usage coverage and client delivery separate from residency."""
    unknown = "未知" if chinese else "unknown"

    def count(value):
        return str(value) if type(value) is int and value >= 0 else unknown

    def duration(value):
        return f"{value:.3f} ms" if type(value) in (int, float) and isfinite(value) and value >= 0 else unknown

    details = ["共享推理入口" if chinese else "shared inference endpoint"]
    for key, label in (("repeats", "重复" if chinese else "repeats"),
                       ("concurrency", "并发" if chinese else "concurrency"),
                       ("request_limit", "总请求上限" if chinese else "request limit")):
        details.append(f"{label} {count(warmup.get(key))}")
    output = {"preserve": "保留原输出预算" if chinese else "preserve output budget",
              "one_token": "输出预算 1 token" if chinese else "output budget 1 token",
              "limited": (f"输出上限 {count(warmup.get('max_output_tokens'))} token" if chinese else
                          f"output budget at most {count(warmup.get('max_output_tokens'))} tokens")}
    details.append(output.get(warmup.get("output_policy"), "输出策略未知" if chinese else "output policy unknown"))
    for owner, key, zh, en in (
        (preparation, "duration_ms", "准备总耗时", "preparation"),
        (preparation, "planning_duration_ms", "规划", "planning"),
        (preparation, "service_duration_ms", "服务预热", "service"),
        (warmup, "duration_ms", "缓存预热", "cache"),
        (preparation, "cleanup_duration_ms", "清理", "cleanup"),
        (warmup, "formal_start_delay_ms", "到正式启动间隔", "formal start gap"),
    ):
        details.append(f"{zh if chinese else en} {duration(owner.get(key))}")
    for usage, attempted, phase in (
        (preparation.get("service_usage"), preparation.get("attempted_requests"), "服务预热" if chinese else "service"),
        (warmup.get("usage"), warmup.get("attempted_requests"), "缓存预热" if chinese else "cache"),
    ):
        usage = usage if isinstance(usage, Mapping) else {}
        for key, zh, en in (("input", "输入", "input"), ("output", "输出", "output")):
            observed, tokens = usage.get(f"{key}_observed_requests"), usage.get(f"{key}_tokens")
            coverage = f"{count(observed)}/{count(attempted)} {'请求' if chinese else 'requests'}"
            label = f"{phase} {zh if chinese else en}"
            if type(observed) is not int or observed <= 0 or type(tokens) is not int or tokens < 0:
                details.append(f"{label} {unknown} ({coverage})")
            else:
                status = ("完整" if chinese else "complete") if observed == attempted else ("部分" if chinese else "partial")
                details.append(f"{label} {tokens} token ({status}, {coverage})")
    covered = f"{count(warmup.get('covered_inputs'))}/{count(warmup.get('input_count'))}"
    details.append(f"{'输入送达' if chinese else 'inputs delivered'} {covered}")
    return details


def load_schedule(reader, run_id, trial, clock):
    profile = trial["load_profile"]
    if profile is None and trial["status"] in {"pending", "running"}:
        profile = trial["parameters"].get("load_profile")
    load = profile.get("load") if profile else None
    if load is None:
        return None
    saved = reader.measurements(run_id, scope="trial", scope_id=trial["trial_id"])
    started = saved.get("load_started", {}).get("started_ns")
    scheduling = trial.get("scheduling") or {}
    diagnostics = saved.get("diagnostics", {})
    result = {"ramp_up_s": load["ramp_up_s"], "hold_s": load["hold_s"],
              "profile": profile, "stage": "not_started", "phase_basis": "planned_timing",
              "hold_completed": scheduling.get("load_completed", False),
              "hold_observed_duration_s": diagnostics.get("hold_observed_duration_s"),
              "drain_duration_ms": scheduling.get("drain_duration_ms"),
              "termination_reason": scheduling.get("termination_reason"),
              "window_cohorts": diagnostics.get("window_cohorts", {}),
              "elapsed_s": None, "position_ms": None,
              "planned_concurrency": None, "planned_request_rate": None,
              "planned_session_rate": None}
    if started is None:
        return result
    ramp_end = started + int(load["ramp_up_s"] * 1e9)
    hold_end = ramp_end + int(load["hold_s"] * 1e9)
    for key, value in (("start", started), ("hold_start", ramp_end), ("hold_end", hold_end)):
        result[key + "_ns"] = str(value)
        result[key + "_ms"] = (value + clock["unix_ns"] - clock["monotonic_ns"]) // 1_000_000 if clock else None
    if trial["status"] in TERMINAL:
        result["stage"] = "finished"
        observed = scheduling.get("offering_stopped_ns")
    elif clock:
        observed = int(time() * 1e9) - clock["unix_ns"] + clock["monotonic_ns"]
        result["stage"] = "ramp" if observed < ramp_end else "hold" if observed < hold_end else "drain"
    else:
        result["stage"] = "clock_not_observed"
        observed = None
    if observed is not None:
        elapsed = max(0, observed - started)
        result["elapsed_s"] = elapsed / 1e9
        position = started + min(elapsed, hold_end - started)
        result["position_ms"] = (position + clock["unix_ns"] - clock["monotonic_ns"]) // 1_000_000 if clock else None
        ramp_ns = ramp_end - started
        fraction = min(elapsed, ramp_ns) / ramp_ns if ramp_ns else 1.0
        target = profile.get("target_concurrency")
        if target is not None:
            result["planned_concurrency"] = 1 + (target - 1) * min(elapsed, ramp_ns) // ramp_ns if ramp_ns else target
        for axis in ("request_rate", "session_rate"):
            target = profile.get("target_" + axis)
            if target is not None:
                result["planned_" + axis] = target * fraction
    return result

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
    if not detail and (not settings.get("enabled") or settings.get("trace_mode", "benchmark") == "benchmark"):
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
        captured = 0
        truncated = False
        common = {"request": lane, "turn_id": row["turn_id"], "attempt": row["attempt"],
                  "trial_id": row["trial_id"], "session_id": row["session_id"], "status": row["status"],
                  "source_record": source_record, "source_order": row["source_order"],
                  "source_session_id": row["source_session_id"], "source_turn_id": row["source_turn_id"],
                  "trace_id": trace["trace_id"] if trace else None,
                  "attempt_span_id": trace["span_id"] if trace else None,
                  "detail_url": dashboard("perf-run", run_id, start, end, trial=trial or "$__all",
                                          selected_turn=row["turn_id"], timeline_page=page)}
        tpot = row["metrics"].get("tpot", {})
        tpot_value = tpot.get("statistics", {}).get("value")
        tpot_text = (f'TPOT：{tpot_value:.6g} {tpot["unit"]} / token'
                     if tpot.get("availability") == "available" and tpot_value is not None
                     else 'TPOT：不可用（' + (tpot.get("unavailable_reason") or "未记录") + '）')

        def interval(begin, finish, phase, label):
            if begin is not None and finish is not None and finish > begin:
                items.append({"id": f'{row["turn_id"]}:{row["attempt"]}:{phase}',
                              "turn_id": row["turn_id"], "attempt": row["attempt"],
                              "request": lane, "status": row["status"],
                              "phase": phase, "label": label, "source": "client_observed",
                              "start": (begin + offset) / 1_000_000,
                              "end": (finish + offset) / 1_000_000,
                              "state": f'{label} · {(finish - begin) / 1_000_000:.6g} ms'
                              f' · Attempt {row["attempt"]}\n{tpot_text}\n{source_text}',
                              "duration_ms": (finish - begin) / 1_000_000})

        streaming_text = request["response_mode"] == "stream" and request["output_kind"] == "text"
        if streaming_text:
            interval(request["started_ns"], request["first_output_ns"], "first_output_wait", "客户端等待首输出")
        else:
            interval(request["started_ns"], request["response_completed_ns"], "response", "非流式或非文本响应")
        if streaming_text:
            interval(request["first_output_ns"], request["last_output_ns"], "output_receive", "客户端接收输出")
            interval(request["last_output_ns"], request["response_completed_ns"], "protocol_finish", "等待协议结束")
        if streaming_text and request["first_output_ns"] is None:
            interval(request["started_ns"], request["response_completed_ns"], "no_output", "未观测到首输出")
        first, last, sent = request["first_output_ns"], request["last_output_ns"], request["started_ns"]
        coverage.append({**common, "captured_outputs": captured,
                         "total_outputs": request["output_event_count"], "truncated": truncated,
                         "output_evidence": ("未创建 Trace" if trace is None else
                                             "Observe：未采集逐输出细节" if settings.get("trace_mode") != "debug" else
                                             "Trace 导出关闭（开销校准）" if not settings.get("trace_export", True) else
                                             "未采样：无逐输出细节" if not sampled else
                                             "未获得或已过期"),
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
            "trace_mode": settings.get("trace_mode"), "trace_export": settings.get("trace_export", True),
            "sample_rate": 1.0 if settings.get("trace_mode") == "debug" else settings.get("sample_rate"), "clock_offset_ns": str(offset),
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
    output["trace_url"] = None
    if trace:
        query = {"refId": "A", "datasource": {"type": "tempo", "uid": "tempo"},
                 "queryType": "traceql", "query": output["trace_id"], "turn_id": output["turn_id"]}
        if output.get("attempt") is not None:
            query["attempt"] = output["attempt"]
        pane = {"datasource": "tempo", "queries": [query]}
        if output["start_ms"] is not None and output["end_ms"] is not None:
            pane["range"] = {"from": str(output["start_ms"]), "to": str(output["end_ms"])}
        output["trace_url"] = "/explore?" + urlencode({
            "schemaVersion": 1, "panes": orjson.dumps({"workbench": pane}).decode(),
        })
    return output
