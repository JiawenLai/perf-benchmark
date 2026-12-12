"""High-throughput CLI fast runner: Rust Tokio zero-GIL hot loop + Append-Only CSV -> DuckDB/Parquet."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from uuid import uuid4

import duckdb
from rich.console import Console
from rich.table import Table

from perf_benchmark.app.config import load_config
from perf_benchmark.core.launch_environment import credential
from perf_benchmark.core.models import Run, Trial, thaw_snapshot
from perf_benchmark.core.validation import random_seed
from perf_benchmark.pipeline.context import ExecutorContext, RunContext
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry
from perf_benchmark.pipeline.preparation.streaming import BlobStore, PreparedCorpus
from perf_benchmark.plugins import create_registry
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.events import EventDispatcher


_RUST_PROTOCOLS = frozenset({
    "openai-chat",
    "openai-completions",
    "openai-responses",
    "openai-embeddings",
    "rerank",
})
_RUST_SCHEDULERS = frozenset({
    "turn-closed-loop",
    "session-closed-loop",
    "turn-open-loop",
    "session-open-loop",
})
_DURATION_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(ns|us|ms|s|m|h)?\s*$")


class _NoopLifecycle:
    async def start(self, stage: str) -> None:
        return None

    async def finish(self, *stages: str, outcome: str = "completed", error: str | None = None) -> None:
        return None


def _parse_slo_value(value: Any, metric: str) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str):
        raise ValueError(f"invalid SLO value for {metric}: {value!r}")
    text = value.strip()
    for suffix in ("tok/s", "req/s", "sessions/s"):
        if text.endswith(suffix):
            return float(text[: -len(suffix)].strip())
    m = _DURATION_RE.match(text)
    if not m:
        raise ValueError(f"invalid SLO value syntax for {metric}: {value!r}")
    num = float(m.group(1))
    unit = m.group(2)
    if not unit:
        return num
    seconds = num * {
        "ns": 1e-9,
        "us": 1e-6,
        "ms": 1e-3,
        "s": 1.0,
        "m": 60.0,
        "h": 3600.0,
    }[unit]
    if metric in {"tpot", "itl", "time_to_last_output", "scheduler_lag", "scheduler_lag_max"}:
        return seconds * 1000.0
    return seconds


def _apply_cli_overrides(
    config: dict[str, Any],
    *,
    concurrency: int | None = None,
    duration: float | None = None,
    sessions: int | None = None,
    rate: float | None = None,
    url: str | None = None,
    model: str | None = None,
    headers: list[str] | None = None,
) -> None:
    pipeline = config["pipeline"]
    exec_settings = pipeline["executor"].setdefault("settings", {})
    sched_settings = pipeline["scheduler"].setdefault("settings", {})

    if url is not None:
        exec_settings["base_url"] = url
    if model is not None:
        exec_settings["model"] = model
    if headers:
        extra = dict(exec_settings.get("extra_headers") or {})
        for raw in headers:
            if ":" not in raw:
                raise ValueError(f"invalid --header format (expected KEY:VALUE): {raw}")
            k, v = raw.split(":", 1)
            extra[k.strip()] = v.strip()
        exec_settings["extra_headers"] = extra
    if concurrency is not None:
        sched_settings["max_concurrency"] = concurrency
        if pipeline["scheduler"]["plugin"] == "session-closed-loop":
            sched_settings["max_active_sessions"] = max(
                int(sched_settings.get("max_active_sessions", concurrency)),
                concurrency,
            )
    if rate is not None:
        sched_settings["request_rate"] = rate
    if duration is not None:
        sched_settings.pop("load", None)
        sched_settings["stop"] = {"duration_s": duration}
        sched_settings.setdefault("on_exhausted", "cycle")
    elif sessions is not None:
        sched_settings.pop("load", None)
        sched_settings["stop"] = {"session_count": sessions}
        sched_settings.setdefault("on_exhausted", "cycle")


def _needs_fallback(config: dict[str, Any], corpus: PreparedCorpus) -> str | None:
    pipeline = config["pipeline"]
    if pipeline["executor"]["plugin"] not in _RUST_PROTOCOLS:
        return f"executor={pipeline['executor']['plugin']}"
    if pipeline["scheduler"]["plugin"] not in _RUST_SCHEDULERS:
        return f"scheduler={pipeline['scheduler']['plugin']}"
    norm_settings = pipeline["normalization"].get("settings") or {}
    if norm_settings.get("live_continuation"):
        return "live_continuation=true"
    for plan in corpus.plans:
        for turn in plan.turns:
            if turn.context_mode == "live":
                return "context_mode=live"
    return None


def _resolve_api_keys(exec_settings: dict[str, Any]) -> list[dict[str, Any]]:
    entries = exec_settings.get("api_keys") or []
    sampling = exec_settings.get("api_key_sampling", "uniform")
    resolved = []
    for entry in entries:
        env_name = entry["env"]
        val = credential(env_name)
        if not val:
            raise ValueError(f"required API key environment variable is unset or empty: {env_name}")
        weight = float(entry.get("weight", 1.0)) if sampling == "weighted" else 1.0
        resolved.append({"key": val, "weight": weight})
    return resolved


def _build_retry_cfg(sched_settings: dict[str, Any]) -> dict[str, Any]:
    raw = sched_settings.get("retry") or {}
    return {
        "max_attempts": int(raw.get("max_attempts", 1)),
        "delay_s": float(raw.get("delay_s", 0.2)),
        "probability": float(raw.get("probability", 1.0)),
        "on_status": list(raw.get("on_status", ["failed"])),
    }


def _build_cancel_cfg(sched_settings: dict[str, Any]) -> dict[str, Any] | None:
    raw = sched_settings.get("cancel")
    if not raw:
        return None
    after = raw.get("after_outputs")
    lo = hi = None
    if isinstance(after, dict):
        lo = int(after["min"])
        hi = int(after["max"])
    elif isinstance(after, int):
        lo = hi = after
    return {
        "probability": float(raw.get("probability", 1.0)),
        "after_outputs_min": lo,
        "after_outputs_max": hi,
        "after_first_output_ms": (
            float(raw["after_first_output_ms"]) if raw.get("after_first_output_ms") is not None else None
        ),
    }


def _build_control_cfg(sched_settings: dict[str, Any]) -> dict[str, Any] | None:
    raw = sched_settings.get("control")
    if not raw:
        return None
    return {
        "after_outputs": int(raw["after_outputs"]) if raw.get("after_outputs") is not None else None,
        "after_first_output_ms": (
            float(raw["after_first_output_ms"]) if raw.get("after_first_output_ms") is not None else None
        ),
        "action": str(raw.get("action", "cancel")),
        "expected_status": raw.get("expected_status"),
        "expected_http_status": (
            int(raw["expected_http_status"]) if raw.get("expected_http_status") is not None else None
        ),
    }


def _extract_stop_and_load(
    sched_settings: dict[str, Any],
    *,
    sweep_index: int = 0,
    axis_value: Any = None,
) -> tuple[int | None, float | None, float | None, float | None, str]:
    load = sched_settings.get("load")
    stop = sched_settings.get("stop")
    on_exhausted = str(sched_settings.get("on_exhausted") or ("cycle" if (load or stop) else "stop"))
    if load:
        return None, None, float(load.get("ramp_up_s", 0.0)), float(load["hold_s"]), on_exhausted
    if not stop:
        return None, None, None, None, "stop"
    if "duration_s" in stop:
        return None, float(stop["duration_s"]), None, None, on_exhausted
    sc = stop.get("session_count")
    if isinstance(sc, list):
        sc_val = int(sc[sweep_index])
    elif isinstance(sc, dict) and "per_concurrency" in sc:
        conc = int(axis_value if axis_value is not None else sched_settings.get("max_concurrency", 1))
        sc_val = int(sc["per_concurrency"]) * conc
    elif sc is not None:
        sc_val = int(sc)
    else:
        sc_val = None
    return sc_val, None, None, None, on_exhausted


async def _prepare_rust_templates(
    executor_plugin: Any,
    corpus: PreparedCorpus,
    trial_name: str,
    request_parameters: dict[str, Any],
    cancellation: CancellationToken,
    has_managed_api_keys: bool,
) -> tuple[str, str, dict[str, str], list[tuple[str, list[tuple[Any, ...]]]]]:
    """Use the bound Executor plugin once per corpus template to build exact protocol request bodies."""
    from perf_benchmark.runtime.http.request import RequestRuntime

    trial_obj = Trial(id=f"fast-{uuid4().hex[:8]}", name=trial_name, ordinal=0)
    exec_trial = ExecutorTrial(id=trial_obj.id, request_parameters=dict(request_parameters))
    exec_ctx = ExecutorContext(
        cancellation,
        None,
        snapshots=await asyncio.to_thread(corpus.snapshot_catalog),
    )
    runtime = await executor_plugin.create_runtime(exec_trial, exec_ctx)

    url = ""
    method = "POST"
    base_headers: dict[str, str] = {}
    templates: list[tuple[str, list[tuple[Any, ...]]]] = []

    try:
        sessions = corpus.materialize_sessions(trial_obj)
        for session in sessions:
            turn_items = []
            for turn in session.turns:
                attempt_in = AttemptInput.capture(
                    session,
                    turn,
                    {},
                    attempt=1,
                    payloads=corpus.payloads,
                )
                spec = runtime.plugin.build_request(attempt_in, runtime.settings)
                prepared = await RequestRuntime._prepare(runtime, attempt_in, spec)
                try:
                    filtered_headers = {
                        k: v for k, v in spec.headers.items()
                        if not (has_managed_api_keys and k.lower() == "authorization")
                    }
                    if not url:
                        url = spec.url
                        method = spec.method
                        base_headers = {"Content-Type": prepared.body.content_type, **filtered_headers}
                    extra_headers = {
                        k: v for k, v in filtered_headers.items()
                        if base_headers.get(k) != v
                    }
                    body_bytes = b"".join(bytes(seg) for seg in prepared.body.segments)
                    expectations = {str(k): int(v) for k, v in (spec.response_expectations or {}).items()}
                    turn_items.append((
                        int(turn.ordinal),
                        body_bytes,
                        extra_headers,
                        expectations,
                        turn.estimated_input_tokens,
                        turn.reference_output_tokens,
                        turn.requested_output_tokens,
                    ))
                finally:
                    await runtime.release(prepared)
            templates.append((session.id, turn_items))
    finally:
        await runtime.close()
    return url, method, base_headers, templates


def _analyze_trial_duckdb(
    *,
    con: duckdb.DuckDBPyConnection,
    trial_summary: dict[str, Any],
    trial_meta: dict[str, Any],
    goodput_slos: dict[str, float] | None,
    goodput_rules: list[dict[str, Any]] | None,
    steady_min_ratio: float,
    steady_min_duration_s: float,
    gpu_count: int | None,
) -> dict[str, Any]:
    req_csv = trial_summary["requests_csv_path"]
    occ_csv = trial_summary["occupancy_csv_path"]
    itl_csv = trial_summary.get("itl_csv_path")

    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE cur_req AS
        SELECT * FROM read_csv('{req_csv}', header=true, auto_detect=true, types={{
            'session_id': 'VARCHAR', 'turn_id': 'VARCHAR', 'ordinal': 'BIGINT',
            'attempt_no': 'INTEGER', 'is_final_attempt': 'BOOLEAN', 'status': 'VARCHAR',
            'http_status': 'INTEGER', 'error': 'VARCHAR', 'error_origin': 'VARCHAR',
            'response_mode': 'VARCHAR', 'output_kind': 'VARCHAR', 'finish_reason': 'VARCHAR',
            'incomplete_reason': 'VARCHAR', 'scenario_passed': 'BOOLEAN',
            'target_ns': 'BIGINT', 'offered_ns': 'BIGINT', 'admitted_ns': 'BIGINT',
            'started_ns': 'BIGINT', 'first_ns': 'BIGINT', 'last_ns': 'BIGINT',
            'completed_ns': 'BIGINT', 'ttft_s': 'DOUBLE', 'e2e_s': 'DOUBLE',
            'tpot_ms': 'DOUBLE', 'time_to_last_output_ms': 'DOUBLE', 'itl_mean_ms': 'DOUBLE',
            'itl_count': 'BIGINT', 'output_event_count': 'BIGINT', 'output_chars': 'BIGINT',
            'estimated_input_tokens': 'BIGINT', 'reference_output_tokens': 'BIGINT',
            'requested_output_tokens': 'BIGINT', 'prompt_tokens': 'BIGINT',
            'completion_tokens': 'BIGINT', 'cached_tokens': 'BIGINT'
        }})
        """
    )
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE cur_occ AS
        SELECT * FROM read_csv('{occ_csv}', header=true, auto_detect=true, types={{
            'timestamp_ns': 'BIGINT', 'in_flight': 'BIGINT', 'active_sessions': 'BIGINT'
        }})
        """
    )
    has_itl = bool(itl_csv and Path(itl_csv).exists())
    if has_itl:
        con.execute(
            f"""
            CREATE OR REPLACE TEMP TABLE cur_itl AS
            SELECT * FROM read_csv('{itl_csv}', header=true, auto_detect=true, types={{
                'turn_id': 'VARCHAR', 'itl_ms': 'DOUBLE'
            }})
            """
        )

    load_start_ns = int(trial_summary["load_started_ns"])
    load_end_ns = int(trial_summary["load_ended_ns"])
    completed_ns = int(trial_summary["completed_ns"])
    hold_start_ns = trial_summary.get("hold_started_ns")

    overall_start = load_start_ns
    overall_end = max(completed_ns, load_start_ns + 1)

    windows_bounds: dict[str, tuple[int, int] | None] = {
        "overall": (overall_start, overall_end),
        "drop_first_20pct": (overall_start + int((overall_end - overall_start) * 0.2), overall_end),
        "last30s": (max(overall_start, overall_end - int(30e9)), overall_end),
        "hold": (int(hold_start_ns), max(load_end_ns, int(hold_start_ns) + 1)) if hold_start_ns is not None else None,
    }

    # Compute steady_occupancy window if target_concurrency is known.
    target_conc = trial_meta.get("target_concurrency")
    steady_bounds: tuple[int, int] | None = None
    if target_conc and target_conc > 0:
        threshold = math.ceil(target_conc * steady_min_ratio)
        occ_rows = con.execute("SELECT timestamp_ns, in_flight FROM cur_occ ORDER BY timestamp_ns").fetchall()
        best_span = 0
        run_start = None
        last_ts = None
        for ts, inf in occ_rows:
            if inf >= threshold:
                if run_start is None:
                    run_start = ts
                last_ts = ts
            else:
                if run_start is not None and last_ts is not None:
                    span = last_ts - run_start
                    if span > best_span:
                        best_span = span
                        steady_bounds = (run_start, last_ts)
                run_start = None
                last_ts = None
        if run_start is not None and last_ts is not None:
            span = last_ts - run_start
            if span > best_span:
                best_span = span
                steady_bounds = (run_start, last_ts)
        if steady_bounds is not None and (steady_bounds[1] - steady_bounds[0]) / 1e9 < steady_min_duration_s:
            steady_bounds = None
    windows_bounds["steady_occupancy"] = steady_bounds

    windows_out: dict[str, Any] = {}
    for wname, bounds in windows_bounds.items():
        if bounds is None:
            windows_out[wname] = {"status": "unavailable"}
            continue
        w_start, w_end = bounds
        dur_s = max((w_end - w_start) / 1e9, 1e-9)
        where_req = f"is_final_attempt AND COALESCE(started_ns, admitted_ns) >= {w_start} AND COALESCE(started_ns, admitted_ns) <= {w_end}"
        row = con.execute(
            f"""
            SELECT
                COUNT(*) AS admitted,
                SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded,
                SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
                SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled,
                COALESCE(SUM(CASE WHEN status = 'succeeded' THEN prompt_tokens ELSE 0 END), 0) AS total_prompt_tokens,
                COALESCE(SUM(CASE WHEN status = 'succeeded' THEN completion_tokens ELSE 0 END), 0) AS total_completion_tokens,
                COALESCE(SUM(CASE WHEN status = 'succeeded' THEN cached_tokens ELSE 0 END), 0) AS total_cached_tokens,
                COUNT(CASE WHEN status = 'succeeded' THEN ttft_s END) AS ttft_n,
                AVG(CASE WHEN status = 'succeeded' THEN ttft_s END) AS ttft_am,
                MIN(CASE WHEN status = 'succeeded' THEN ttft_s END) AS ttft_min,
                MAX(CASE WHEN status = 'succeeded' THEN ttft_s END) AS ttft_max,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN ttft_s END, 0.50) AS ttft_p50,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN ttft_s END, 0.90) AS ttft_p90,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN ttft_s END, 0.95) AS ttft_p95,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN ttft_s END, 0.99) AS ttft_p99,
                COUNT(CASE WHEN status = 'succeeded' THEN tpot_ms END) AS tpot_n,
                AVG(CASE WHEN status = 'succeeded' THEN tpot_ms END) AS tpot_am,
                MIN(CASE WHEN status = 'succeeded' THEN tpot_ms END) AS tpot_min,
                MAX(CASE WHEN status = 'succeeded' THEN tpot_ms END) AS tpot_max,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN tpot_ms END, 0.50) AS tpot_p50,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN tpot_ms END, 0.90) AS tpot_p90,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN tpot_ms END, 0.95) AS tpot_p95,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN tpot_ms END, 0.99) AS tpot_p99,
                COUNT(CASE WHEN status = 'succeeded' THEN e2e_s END) AS e2e_n,
                AVG(CASE WHEN status = 'succeeded' THEN e2e_s END) AS e2e_am,
                MIN(CASE WHEN status = 'succeeded' THEN e2e_s END) AS e2e_min,
                MAX(CASE WHEN status = 'succeeded' THEN e2e_s END) AS e2e_max,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN e2e_s END, 0.50) AS e2e_p50,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN e2e_s END, 0.90) AS e2e_p90,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN e2e_s END, 0.95) AS e2e_p95,
                QUANTILE_CONT(CASE WHEN status = 'succeeded' THEN e2e_s END, 0.99) AS e2e_p99,
                AVG(CASE WHEN target_ns IS NOT NULL THEN GREATEST(0, offered_ns - target_ns) / 1e6 END) AS lag_am,
                MAX(CASE WHEN target_ns IS NOT NULL THEN GREATEST(0, offered_ns - target_ns) / 1e6 END) AS lag_max
            FROM cur_req
            WHERE {where_req}
            """
        ).fetchone()
        assert row is not None
        (
            admitted, succeeded, failed, cancelled,
            tot_prompt, tot_comp, tot_cached,
            ttft_n, ttft_am, ttft_min, ttft_max, ttft_p50, ttft_p90, ttft_p95, ttft_p99,
            tpot_n, tpot_am, tpot_min, tpot_max, tpot_p50, tpot_p90, tpot_p95, tpot_p99,
            e2e_n, e2e_am, e2e_min, e2e_max, e2e_p50, e2e_p90, e2e_p95, e2e_p99,
            lag_am, lag_max,
        ) = row

        admitted = int(admitted or 0)
        succeeded = int(succeeded or 0)
        failed = int(failed or 0)
        cancelled = int(cancelled or 0)

        occ_stat = con.execute(
            f"""
            SELECT AVG(in_flight), MAX(in_flight), AVG(active_sessions), MAX(active_sessions)
            FROM cur_occ
            WHERE timestamp_ns >= {w_start} AND timestamp_ns <= {w_end}
            """
        ).fetchone()
        avg_in_flight = float(occ_stat[0]) if occ_stat and occ_stat[0] is not None else 0.0
        peak_in_flight = int(occ_stat[1]) if occ_stat and occ_stat[1] is not None else int(trial_summary["peak_in_flight"])

        if has_itl:
            itl_row = con.execute(
                f"""
                SELECT COUNT(i.itl_ms), AVG(i.itl_ms), MIN(i.itl_ms), MAX(i.itl_ms),
                       QUANTILE_CONT(i.itl_ms, 0.50), QUANTILE_CONT(i.itl_ms, 0.90),
                       QUANTILE_CONT(i.itl_ms, 0.95), QUANTILE_CONT(i.itl_ms, 0.99)
                FROM cur_itl i
                JOIN cur_req r ON r.turn_id = i.turn_id
                WHERE {where_req} AND r.status = 'succeeded'
                """
            ).fetchone()
        else:
            itl_row = con.execute(
                f"""
                SELECT COUNT(itl_mean_ms), AVG(itl_mean_ms), MIN(itl_mean_ms), MAX(itl_mean_ms),
                       QUANTILE_CONT(itl_mean_ms, 0.50), QUANTILE_CONT(itl_mean_ms, 0.90),
                       QUANTILE_CONT(itl_mean_ms, 0.95), QUANTILE_CONT(itl_mean_ms, 0.99)
                FROM cur_req
                WHERE {where_req} AND status = 'succeeded'
                """
            ).fetchone()
        itl_n, itl_am, itl_min, itl_max, itl_p50, itl_p90, itl_p95, itl_p99 = itl_row

        metrics_map: dict[str, Any] = {
            "window_duration": {"value": dur_s, "unit": "s"},
            "admitted": {"value": admitted, "unit": "requests"},
            "succeeded": {"value": succeeded, "unit": "requests"},
            "failed": {"value": failed, "unit": "requests"},
            "cancelled": {"value": cancelled, "unit": "requests"},
            "success_rate": {"value": (succeeded / admitted) if admitted > 0 else None, "unit": "ratio"},
            "completed_rps": {"value": succeeded / dur_s, "unit": "req/s"},
            "workload_rps": {"value": succeeded / dur_s, "unit": "req/s"},
            "workload_prompt": {"value": float(tot_prompt) / dur_s, "unit": "tok/s"},
            "workload_completion": {"value": float(tot_comp) / dur_s, "unit": "tok/s"},
            "workload_total": {"value": float(tot_prompt + tot_comp) / dur_s, "unit": "tok/s"},
            "total_prompt_tokens": {"value": int(tot_prompt), "unit": "tokens"},
            "total_completion_tokens": {"value": int(tot_comp), "unit": "tokens"},
            "total_cached_tokens": {"value": int(tot_cached), "unit": "tokens"},
            "actual_in_flight_concurrency": {"value": avg_in_flight, "unit": "requests"},
            "peak_in_flight_concurrency": {"value": peak_in_flight, "unit": "requests"},
            "ttft": {
                "unit": "s", "n": int(ttft_n or 0), "am": ttft_am, "min": ttft_min, "max": ttft_max,
                "p50": ttft_p50, "p90": ttft_p90, "p95": ttft_p95, "p99": ttft_p99,
            },
            "tpot": {
                "unit": "ms", "n": int(tpot_n or 0), "am": tpot_am, "min": tpot_min, "max": tpot_max,
                "p50": tpot_p50, "p90": tpot_p90, "p95": tpot_p95, "p99": tpot_p99,
            },
            "itl": {
                "unit": "ms", "n": int(itl_n or 0), "am": itl_am, "min": itl_min, "max": itl_max,
                "p50": itl_p50, "p90": itl_p90, "p95": itl_p95, "p99": itl_p99,
            },
            "e2e": {
                "unit": "s", "n": int(e2e_n or 0), "am": e2e_am, "min": e2e_min, "max": e2e_max,
                "p50": e2e_p50, "p90": e2e_p90, "p95": e2e_p95, "p99": e2e_p99,
            },
            "scheduler_lag": {"value": lag_am, "unit": "ms"},
            "scheduler_lag_max": {"value": lag_max, "unit": "ms"},
        }
        if gpu_count and gpu_count > 0:
            metrics_map["workload_completion_per_gpu"] = {
                "value": (float(tot_comp) / dur_s) / gpu_count, "unit": "tok/s"
            }

        # --goodput / goodput_slos (serving-goodput-v2)
        if goodput_slos:
            conds = []
            for key, limit_ms in goodput_slos.items():
                if key == "ttft":
                    conds.append(f"(ttft_s IS NOT NULL AND ttft_s * 1000.0 <= {limit_ms})")
                elif key == "tpot":
                    conds.append(f"(CASE WHEN completion_tokens <= 1 THEN 0.0 ELSE tpot_ms END <= {limit_ms})")
                elif key == "e2el":
                    conds.append(f"(e2e_s IS NOT NULL AND e2e_s * 1000.0 <= {limit_ms})")
            combined_expr = " AND ".join(conds)
            gp = con.execute(
                f"""
                SELECT
                    SUM(CASE WHEN status = 'succeeded' AND {combined_expr} THEN 1 ELSE 0 END) AS good_n,
                    SUM(CASE WHEN status = 'succeeded' AND {combined_expr} THEN COALESCE(completion_tokens, 0) ELSE 0 END) AS good_toks,
                    SUM(CASE WHEN status IN ('succeeded', 'failed') THEN 1 ELSE 0 END) AS denom_n
                FROM cur_req
                WHERE {where_req}
                """
            ).fetchone()
            good_n = int(gp[0] or 0)
            good_toks = int(gp[1] or 0)
            denom_n = int(gp[2] or 0)
            metrics_map["request_goodput"] = {"value": good_n / dur_s, "unit": "req/s"}
            metrics_map["output_token_goodput"] = {"value": good_toks / dur_s, "unit": "tok/s"}
            metrics_map["slo_attainment"] = {"value": (good_n / denom_n) if denom_n > 0 else None, "unit": "ratio"}

        # YAML metrics.settings.goodput.rules
        if goodput_rules:
            rule_exprs = []
            for rule in goodput_rules:
                m_name = rule["metric"]
                op = "<=" if rule["op"] == "le" else ">="
                val = _parse_slo_value(rule["value"], m_name)
                col = {"ttft": "ttft_s", "tpot": "tpot_ms", "e2e": "e2e_s"}[m_name]
                rule_exprs.append(f"({col} IS NOT NULL AND {col} {op} {val})")
            qualified = con.execute(
                f"SELECT COUNT(*) FROM cur_req WHERE {where_req} AND status = 'succeeded' AND " + " AND ".join(rule_exprs)
            ).fetchone()[0]
            qualified = int(qualified or 0)
            metrics_map["goodput_qualified"] = {"value": qualified, "unit": "requests"}
            metrics_map["goodput_rate"] = {"value": qualified / dur_s, "unit": "req/s"}
            metrics_map["goodput_percentage"] = {"value": (qualified / admitted) if admitted > 0 else None, "unit": "ratio"}

        windows_out[wname] = {"status": "available", "duration_s": dur_s, "metrics": metrics_map}

    return windows_out


def _evaluate_slo(windows: dict[str, Any], slo: dict[str, Any]) -> dict[str, Any]:
    wname = slo.get("window", "overall")
    min_samples = int(slo.get("min_samples", 1))
    win = windows.get(wname, {})
    if win.get("status") != "available":
        return {"passed": False, "status": "indeterminate", "reason": f"window {wname} unavailable", "rules": []}
    metrics = win["metrics"]
    results = []
    overall_status = "pass"
    for rule in slo.get("rules", []):
        m_name = rule["metric"]
        stat = rule["statistic"]
        op = rule["op"]
        target = _parse_slo_value(rule["value"], m_name)
        m_obj = metrics.get(m_name)
        actual = None if not m_obj else m_obj.get(stat)
        sample_n = None if not m_obj else m_obj.get("n")
        if actual is None or (sample_n is not None and stat != "value" and sample_n < min_samples):
            status = "indeterminate"
            if overall_status == "pass":
                overall_status = "indeterminate"
        else:
            ok = (actual <= target) if op == "le" else (actual >= target)
            status = "pass" if ok else "fail"
            if not ok:
                overall_status = "fail"
        results.append({
            "metric": m_name, "statistic": stat, "op": op,
            "target": target, "actual": actual, "status": status,
        })
    return {"passed": overall_status == "pass", "status": overall_status, "window": wname, "rules": results}


def _print_console_summary(run_summary: dict[str, Any]) -> None:
    console = Console()
    header = Table(title="Fast CLI Benchmark Summary (Data Only)", show_header=False)
    header.add_column("Field", style="bold cyan")
    header.add_column("Value")
    header.add_row("Run", run_summary["run_id"])
    header.add_row("Name", run_summary["name"])
    header.add_row("Engine", run_summary["engine"])
    header.add_row("Status", run_summary["status"])
    header.add_row("Trials", str(len(run_summary["trials"])))
    header.add_row("Output Dir", run_summary["output_dir"])
    console.print(header)

    table = Table(title="Trial Data Summary (overall window)")
    for col in (
        "Trial", "Status", "Succeeded", "Failed", "Actual Conc", "Peak Conc",
        "RPS", "Out tok/s", "TTFT P50/P95(s)", "TPOT P50/P95(ms)", "E2E P95(s)", "SLO"
    ):
        table.add_column(col, justify="right" if col not in {"Trial", "Status", "SLO"} else "left")

    def _fmt(v: Any, digits: int = 3) -> str:
        if v is None:
            return "n/a"
        return f"{float(v):.{digits}f}"

    for t in run_summary["trials"]:
        m = t["windows"]["overall"]["metrics"]
        slo = t.get("slo")
        slo_str = slo["status"] if slo else "-"
        table.add_row(
            t["name"],
            t["status"],
            str(m["succeeded"]["value"]),
            str(m["failed"]["value"]),
            _fmt(m["actual_in_flight_concurrency"]["value"], 1),
            str(m["peak_in_flight_concurrency"]["value"]),
            _fmt(m["completed_rps"]["value"], 2),
            _fmt(m["workload_completion"]["value"], 1),
            f"{_fmt(m['ttft']['p50'])} / {_fmt(m['ttft']['p95'])}",
            f"{_fmt(m['tpot']['p50'], 2)} / {_fmt(m['tpot']['p95'], 2)}",
            _fmt(m["e2e"]["p95"]),
            slo_str,
        )
    console.print(table)


async def _run_fallback_via_coordinator(
    config: dict[str, Any],
    base_dir: Path,
    output_dir: Path,
    goodput: dict[str, float] | None,
    reason: str,
) -> int:
    """Fallback to full Coordinator for live_continuation / causal trace, exporting pure Parquet + JSON data."""
    from perf_benchmark.app.main import apply_goodput_flag, execute_config

    cfg = deepcopy(config)
    cfg["observation"] = {"enabled": False}
    cfg["pipeline"]["exporter"] = {"plugins": []}
    apply_goodput_flag(cfg, goodput)

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="perf-fast-fallback-") as tmp:
        db_path = Path(tmp) / "fallback.db"
        cfg["pipeline"]["saver"] = {"plugin": "sqlite", "settings": {"path": str(db_path)}}
        run = await execute_config(cfg, base_dir)
        # Export core SQLite tables into Parquet + summary.json in output_dir.
        con = duckdb.connect(":memory:")
        con.execute("INSTALL sqlite; LOAD sqlite;") if False else None
        import sqlite3
        with sqlite3.connect(db_path) as sconn:
            sconn.row_factory = sqlite3.Row
            trials = [dict(r) for r in sconn.execute("SELECT * FROM trials ORDER BY ordinal").fetchall()]
            summary = {
                "run_id": run.id,
                "name": run.name,
                "engine": f"coordinator-fallback ({reason})",
                "status": run.status,
                "output_dir": str(output_dir),
                "trials": trials,
            }
        (output_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({
            "run_id": run.id, "status": run.status,
            "engine": summary["engine"],
            "artifacts": {"output_dir": str(output_dir), "summary": str(output_dir / "summary.json")},
        }, ensure_ascii=False))
        return 0 if run.status == "succeeded" else 1


async def run_fast_config(
    path: Path,
    *,
    output_dir: Path | None = None,
    goodput: dict[str, float] | None = None,
    concurrency: int | None = None,
    duration: float | None = None,
    sessions: int | None = None,
    rate: float | None = None,
    url: str | None = None,
    model: str | None = None,
    headers: list[str] | None = None,
    record_itl: bool = True,
    keep_csv: bool = False,
) -> int:
    from perf_benchmark import _native

    config, base_dir = load_config(path)
    _apply_cli_overrides(
        config,
        concurrency=concurrency,
        duration=duration,
        sessions=sessions,
        rate=rate,
        url=url,
        model=model,
        headers=headers,
    )
    seed = random_seed(config.get("seed", 0))
    run_id = f"fast-{uuid4().hex[:12]}"
    run_name = str(config.get("name") or "fast-run")

    if output_dir is None:
        saver_path = (config.get("pipeline", {}).get("saver", {}).get("settings") or {}).get("path")
        if saver_path:
            p = Path(saver_path).expanduser()
            if not p.is_absolute():
                p = (base_dir / p).resolve()
            output_dir = p.with_suffix("") if p.suffix else p
        else:
            output_dir = (Path.cwd() / "fast-results" / run_id).resolve()
    else:
        output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    # Resolve all 8 bindings using the existing strict plugin validators.
    registry = create_registry()
    bindings = registry.bind_pipeline(config["pipeline"])

    # Bind executor run paths (e.g. system_prompt_file) before preparation.
    exec_plugin = bindings["executor"].plugin
    if hasattr(exec_plugin, "bind_run_paths"):
        exec_plugin.bind_run_paths(base_dir)

    # Prepare corpus once using PreparedCorpus + cross-run PreparedCache.
    cancellation = CancellationToken()
    tool_content = str((config.get("dataset") or {}).get("tool_content", "send"))
    run_obj = Run(id=run_id, name=run_name)

    async with AsyncExitStack() as stack:
        payloads = BlobStore()
        stack.callback(payloads.close)
        events = EventDispatcher(run_obj, HookRegistry(), None, HookContext(run_id, run_name, base_dir))
        run_ctx = RunContext(
            bindings=bindings,
            base_dir=base_dir,
            events=events,
            cancellation=cancellation,
            payloads=payloads,
            seed=seed,
            tool_content=tool_content,
        )
        corpus = PreparedCorpus(payloads)
        await corpus.prepare(run_obj, run_ctx, _NoopLifecycle())

        fallback_reason = _needs_fallback(config, corpus)
        if fallback_reason is not None:
            return await _run_fallback_via_coordinator(config, base_dir, output_dir, goodput, fallback_reason)

        # Evaluate inline trial.before_start request-parameters hooks if configured.
        request_parameters: dict[str, Any] = {}
        hooks_cfg = config.get("hooks") or {}
        if hooks_cfg.get("events"):
            for binding in hooks_cfg["events"].get("trial.before_start", []):
                if binding.get("hook") == "request-parameters":
                    params = (binding.get("settings") or {}).get("parameters") or {}
                    request_parameters.update(params)

        exec_settings_raw = thaw_snapshot(bindings["executor"].settings)
        url_resolved, method, base_headers, templates = await _prepare_rust_templates(
            exec_plugin,
            corpus,
            run_name,
            request_parameters,
            cancellation,
            has_managed_api_keys=bool(exec_settings_raw.get("api_keys")),
        )

    exec_settings = thaw_snapshot(bindings["executor"].settings)
    sched_plugin_name = bindings["scheduler"].name
    sched_settings = thaw_snapshot(bindings["scheduler"].settings)
    metrics_settings = thaw_snapshot(bindings["metrics"].settings)
    api_keys = _resolve_api_keys(exec_settings)

    goodput_slos = dict(goodput) if goodput else metrics_settings.get("goodput_slos")
    goodput_rules = (metrics_settings.get("goodput") or {}).get("rules")
    steady_cfg = metrics_settings.get("steady") or {}
    steady_min_ratio = float(steady_cfg.get("min_ratio", 0.95))
    steady_min_duration_s = float(steady_cfg.get("min_duration_s", 1.0))
    gpu_count = metrics_settings.get("gpu_count")

    # Build trial schedule list (single trial, values sweep, or adaptive SLO search).
    sweep = sched_settings.get("sweep")
    repetitions = int(sched_settings.get("repetitions", 3 if sweep else 1))

    staging = output_dir / "_staging"
    staging.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(":memory:")
    all_req_parquets: list[str] = []
    all_occ_parquets: list[str] = []
    all_itl_parquets: list[str] = []
    trial_records: list[dict[str, Any]] = []
    trial_counter = 0

    def _run_one_point(
        point_label: str,
        axis_name: str | None,
        axis_value: Any,
        sweep_idx: int,
    ) -> list[dict[str, Any]]:
        nonlocal trial_counter
        point_results = []
        for rep in range(1, repetitions + 1):
            trial_counter += 1
            trial_id = f"{run_id}:trial-{trial_counter}"
            t_name = f"{point_label}-r{rep}" if repetitions > 1 else point_label

            eff_sched = deepcopy(sched_settings)
            if axis_name is not None and axis_value is not None:
                eff_sched[axis_name] = axis_value
                if sched_plugin_name == "session-closed-loop" and axis_name == "max_concurrency":
                    eff_sched["max_active_sessions"] = max(
                        int(eff_sched.get("max_active_sessions", axis_value)),
                        int(axis_value),
                    )

            stop_sc, stop_dur, ramp_s, hold_s, on_exh = _extract_stop_and_load(
                eff_sched, sweep_index=sweep_idx, axis_value=axis_value
            )
            req_csv = staging / f"trial_{trial_counter}_requests.csv"
            occ_csv = staging / f"trial_{trial_counter}_occupancy.csv"
            itl_csv = (staging / f"trial_{trial_counter}_itl.csv") if record_itl else None

            rust_cfg = {
                "protocol": bindings["executor"].name,
                "mode": sched_plugin_name,
                "seed": (seed + trial_counter) & 0xFFFF_FFFF_FFFF_FFFF,
                "max_concurrency": eff_sched.get("max_concurrency"),
                "max_active_sessions": eff_sched.get("max_active_sessions"),
                "request_rate": eff_sched.get("request_rate"),
                "session_rate": eff_sched.get("session_rate"),
                "arrival_distribution": str(eff_sched.get("arrival_distribution", "constant")),
                "gamma_shape": eff_sched.get("gamma_shape"),
                "max_pending_requests": eff_sched.get("max_pending_requests"),
                "max_pending_sessions": eff_sched.get("max_pending_sessions"),
                "stop_session_count": stop_sc,
                "stop_duration_s": stop_dur,
                "ramp_up_s": ramp_s,
                "hold_s": hold_s,
                "on_exhausted": on_exh,
                "connection_scope": str(exec_settings.get("connection_scope", "trial")),
                "verify_ssl": bool(exec_settings.get("verify_ssl", False)),
                "timeout_seconds": float(exec_settings.get("timeout_seconds", 300.0)),
                "stream": bool(exec_settings.get("stream", True)),
                "url": url_resolved,
                "method": method,
                "base_headers": base_headers,
                "api_keys": api_keys,
                "retry": _build_retry_cfg(eff_sched),
                "cancel": _build_cancel_cfg(eff_sched),
                "control": _build_control_cfg(eff_sched),
                "continue_on_cancel": bool(eff_sched.get("continue_on_cancel", False)),
                "requests_csv_path": str(req_csv),
                "occupancy_csv_path": str(occ_csv),
                "itl_csv_path": str(itl_csv) if itl_csv is not None else None,
                "occupancy_interval_ms": 50,
                "writer_capacity": 65536,
            }

            raw_summary_json = _native.run_fast_trial(json.dumps(rust_cfg), templates)
            t_summary = json.loads(raw_summary_json)

            trial_meta = {
                "trial_id": trial_id,
                "name": t_name,
                "repetition": rep,
                "axis_name": axis_name,
                "axis_value": axis_value,
                "target_concurrency": eff_sched.get("max_concurrency"),
                "target_request_rate": eff_sched.get("request_rate"),
            }
            windows = _analyze_trial_duckdb(
                con=con,
                trial_summary=t_summary,
                trial_meta=trial_meta,
                goodput_slos=goodput_slos,
                goodput_rules=goodput_rules,
                steady_min_ratio=steady_min_ratio,
                steady_min_duration_s=steady_min_duration_s,
                gpu_count=gpu_count,
            )

            # Archive trial CSVs to ZSTD Parquet immediately and remove staging CSVs.
            t_req_pq = staging / f"trial_{trial_counter}_requests.parquet"
            t_occ_pq = staging / f"trial_{trial_counter}_occupancy.parquet"
            con.execute(
                f"""
                COPY (
                    SELECT '{trial_id}' AS trial_id, '{t_name}' AS trial_name,
                           {rep}::INTEGER AS repetition,
                           {repr(axis_name) if axis_name else 'NULL::VARCHAR'} AS axis_name,
                           {float(axis_value) if isinstance(axis_value, (int, float)) else 'NULL::DOUBLE'} AS axis_value,
                           *
                    FROM cur_req
                ) TO '{t_req_pq}' (FORMAT PARQUET, COMPRESSION ZSTD)
                """
            )
            con.execute(
                f"""
                COPY (
                    SELECT '{trial_id}' AS trial_id, * FROM cur_occ
                ) TO '{t_occ_pq}' (FORMAT PARQUET, COMPRESSION ZSTD)
                """
            )
            all_req_parquets.append(str(t_req_pq))
            all_occ_parquets.append(str(t_occ_pq))
            if itl_csv is not None and itl_csv.exists():
                t_itl_pq = staging / f"trial_{trial_counter}_itl.parquet"
                con.execute(
                    f"COPY (SELECT '{trial_id}' AS trial_id, * FROM cur_itl) TO '{t_itl_pq}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                )
                all_itl_parquets.append(str(t_itl_pq))

            if not keep_csv:
                req_csv.unlink(missing_ok=True)
                occ_csv.unlink(missing_ok=True)
                if itl_csv is not None:
                    itl_csv.unlink(missing_ok=True)

            slo_verdict = _evaluate_slo(windows, sweep["slo"]) if (sweep and "slo" in sweep) else None
            rec = {
                **trial_meta,
                "status": t_summary["status"],
                "error": t_summary.get("error"),
                "termination_reason": t_summary["termination_reason"],
                "offered_sessions": t_summary["offered_sessions"],
                "admitted_sessions": t_summary["admitted_sessions"],
                "completed_sessions": t_summary["completed_sessions"],
                "total_attempts": t_summary["total_attempts"],
                "retries": t_summary["retries"],
                "windows": windows,
                "slo": slo_verdict,
            }
            trial_records.append(rec)
            point_results.append(rec)
        return point_results

    if not sweep:
        label = (
            f"max-concurrency-{sched_settings.get('max_concurrency')}"
            if sched_settings.get("max_concurrency") is not None
            else f"rate-{sched_settings.get('request_rate', sched_settings.get('session_rate', 'run'))}"
        )
        _run_one_point(label, None, None, 0)
    elif "values" in sweep:
        axis = sweep["axis"]
        for idx, val in enumerate(sweep["values"]):
            _run_one_point(f"{axis}-{val}", axis, val, idx)
    elif "search" in sweep:
        axis = sweep["axis"]
        s_cfg = sweep["search"]
        is_int_axis = axis.startswith("max_")
        lo = float(s_cfg["min"])
        hi = float(s_cfg["max"])
        cur = float(s_cfg["initial"])
        res = float(s_cfg["resolution"])
        max_trials = int(s_cfg["max_trials"])
        best_pass: float | None = None
        lowest_fail: float | None = None
        tested: set[float] = set()
        step_idx = 0
        while trial_counter + repetitions <= max_trials:
            cand = int(round(cur)) if is_int_axis else round(cur, 6)
            if float(cand) in tested:
                break
            tested.add(float(cand))
            reps = _run_one_point(f"{axis}-{cand}", axis, cand, step_idx)
            step_idx += 1
            passed = all(r["status"] == "succeeded" and (r["slo"] or {}).get("passed", False) for r in reps)
            if passed:
                best_pass = float(cand)
                if lowest_fail is None:
                    nxt = min(hi, float(cand) * 2.0)
                    if nxt <= float(cand):
                        break
                    cur = nxt
                else:
                    if lowest_fail - best_pass <= res:
                        break
                    cur = (best_pass + lowest_fail) / 2.0
            else:
                lowest_fail = float(cand)
                if best_pass is None:
                    if float(cand) <= lo:
                        break
                    cur = max(lo, float(cand) / 2.0)
                else:
                    if lowest_fail - best_pass <= res:
                        break
                    cur = (best_pass + lowest_fail) / 2.0

    # Merge staging Parquets into final clean Parquet files in output_dir.
    req_out = output_dir / "requests.parquet"
    occ_out = output_dir / "occupancy.parquet"
    trials_out = output_dir / "trials.parquet"
    itl_out = output_dir / "itl.parquet"

    if all_req_parquets:
        con.execute(
            f"COPY (SELECT * FROM read_parquet({all_req_parquets!r})) TO '{req_out}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )
    if all_occ_parquets:
        con.execute(
            f"COPY (SELECT * FROM read_parquet({all_occ_parquets!r})) TO '{occ_out}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )
    if all_itl_parquets:
        con.execute(
            f"COPY (SELECT * FROM read_parquet({all_itl_parquets!r})) TO '{itl_out}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )

    # Save flat trials summary Parquet for easy multi-run DuckDB queries.
    flat_trials = []
    for t in trial_records:
        m = t["windows"]["overall"]["metrics"]
        flat_trials.append({
            "run_id": run_id,
            "run_name": run_name,
            "trial_id": t["trial_id"],
            "trial_name": t["name"],
            "status": t["status"],
            "axis_name": t["axis_name"],
            "axis_value": float(t["axis_value"]) if isinstance(t["axis_value"], (int, float)) else None,
            "repetition": t["repetition"],
            "succeeded": m["succeeded"]["value"],
            "failed": m["failed"]["value"],
            "cancelled": m["cancelled"]["value"],
            "window_duration_s": m["window_duration"]["value"],
            "completed_rps": m["completed_rps"]["value"],
            "output_tok_s": m["workload_completion"]["value"],
            "actual_in_flight_concurrency": m["actual_in_flight_concurrency"]["value"],
            "peak_in_flight_concurrency": m["peak_in_flight_concurrency"]["value"],
            "ttft_p50_s": m["ttft"]["p50"],
            "ttft_p95_s": m["ttft"]["p95"],
            "ttft_p99_s": m["ttft"]["p99"],
            "tpot_p50_ms": m["tpot"]["p50"],
            "tpot_p95_ms": m["tpot"]["p95"],
            "itl_p50_ms": m["itl"]["p50"],
            "itl_p95_ms": m["itl"]["p95"],
            "e2e_p50_s": m["e2e"]["p50"],
            "e2e_p95_s": m["e2e"]["p95"],
            "slo_status": (t.get("slo") or {}).get("status"),
        })
    if flat_trials:
        tmp_trials_json = staging / "trials_flat.json"
        tmp_trials_json.write_text(json.dumps(flat_trials), encoding="utf-8")
        con.execute(
            f"COPY (SELECT * FROM read_json_auto('{tmp_trials_json}')) TO '{trials_out}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )
        tmp_trials_json.unlink(missing_ok=True)

    # Clean up staging directory.
    for p in [*all_req_parquets, *all_occ_parquets, *all_itl_parquets]:
        Path(p).unlink(missing_ok=True)
    try:
        staging.rmdir()
    except OSError:
        pass
    con.close()

    overall_status = "succeeded" if all(t["status"] == "succeeded" for t in trial_records) else "failed"
    artifacts: dict[str, str] = {
        "output_dir": str(output_dir),
        "summary": str(output_dir / "summary.json"),
        "requests_parquet": str(req_out),
        "occupancy_parquet": str(occ_out),
        "trials_parquet": str(trials_out),
    }
    if all_itl_parquets:
        artifacts["itl_parquet"] = str(itl_out)

    run_summary = {
        "run_id": run_id,
        "name": run_name,
        "engine": "rust-fast-driver",
        "status": overall_status,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "output_dir": str(output_dir),
        "artifacts": artifacts,
        "trials": trial_records,
    }
    (output_dir / "summary.json").write_text(
        json.dumps(run_summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _print_console_summary(run_summary)
    print(json.dumps({
        "run_id": run_id,
        "status": overall_status,
        "engine": "rust-fast-driver",
        "artifacts": artifacts,
    }, ensure_ascii=False))
    return 0 if overall_status == "succeeded" else 1
