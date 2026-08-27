from __future__ import annotations

import math
import sqlite3
from typing import Mapping

_STEADY_NAME = "fixed_target_occupancy"
_SIGNAL_IN_FLIGHT = "in_flight_requests"
_SIGNAL_SESSIONS = "active_sessions"

def resolve_binding(
    workload_kind: str, workload_config: Mapping[str, object]
) -> tuple[str | None, int | None, str | None]:
    """Derive occupancy signal and target from closed-loop load workloads only.

    - ``fixed-concurrency`` → in-flight requests vs ``concurrency``
    - ``fixed-active-sessions`` → active sessions vs ``active_sessions``

    Open-loop workloads (``request-rate``, ``historical-replay``,
    ``session-request-rate``, …) have no fixed occupancy target and return
    ``signal_not_applicable``.
    """
    if workload_kind == "fixed-concurrency":
        configured = workload_config.get("concurrency")
        if configured is not None:
            return _SIGNAL_IN_FLIGHT, int(configured), "request_results"
        return None, None, None
    if workload_kind == "fixed-active-sessions":
        configured = workload_config.get("active_sessions")
        if configured is not None:
            return _SIGNAL_SESSIONS, int(configured), "session_results"
        return None, None, None
    return None, None, None


def project(
    connection: sqlite3.Connection,
    trial_id: str,
    measured_bounds: tuple[int, int],
    workload_kind: str,
    workload_config: Mapping[str, object],
    policy: Mapping[str, object],
) -> dict[str, object]:
    if policy.get("name") != _STEADY_NAME:
        raise ValueError(f"steady policy name must be {_STEADY_NAME}")
    measured_start_ns, measured_end_ns = measured_bounds
    signal, target, table = resolve_binding(workload_kind, workload_config)
    target_concurrency, target_sessions = _configured_targets(
        workload_kind, workload_config, signal, target
    )
    if signal is None or target is None or table is None:
        return {
            "bounds_ns": None,
            "maximum": None,
            "threshold": None,
            "underfill_ns": 0,
            "target_concurrency": target_concurrency,
            "target_active_sessions": target_sessions,
            "diagnostics": {
                "policy": _STEADY_NAME,
                "signal": None,
                "available": False,
                "reason": "signal_not_applicable",
            },
        }
    ratio = float(policy["min_ratio"])
    minimum_ns = int(float(policy["min_duration_s"]) * 1e9)
    threshold = math.ceil(target * ratio)
    completed = "COALESCE(completed_ns, ?)" if table == "session_results" else "completed_ns"
    params = (
        (trial_id, measured_end_ns, trial_id)
        if table == "session_results"
        else (trial_id, trial_id)
    )
    rows = connection.execute(
        f"SELECT timestamp_ns, SUM(delta) FROM ("
        f"SELECT started_ns AS timestamp_ns, 1 AS delta FROM {table} "
        "WHERE trial_id=? AND phase != 'warmup' UNION ALL "
        f"SELECT {completed} AS timestamp_ns, -1 AS delta FROM {table} "
        "WHERE trial_id=? AND phase != 'warmup'"
        ") GROUP BY timestamp_ns ORDER BY timestamp_ns",
        params,
    )
    occupancy = maximum = underfill_ns = 0
    previous_ns = measured_start_ns
    candidate_start: int | None = None
    best: tuple[int, int] | None = None
    for raw_timestamp, delta in rows:
        timestamp = min(measured_end_ns, max(measured_start_ns, int(raw_timestamp)))
        if timestamp > previous_ns:
            if occupancy >= threshold:
                candidate_start = previous_ns if candidate_start is None else candidate_start
            else:
                underfill_ns += timestamp - previous_ns
                if candidate_start is not None:
                    candidate = (candidate_start, previous_ns)
                    if best is None or candidate[1] - candidate[0] > best[1] - best[0]:
                        best = candidate
                    candidate_start = None
        occupancy += int(delta)
        maximum = max(maximum, occupancy)
        previous_ns = timestamp
    if previous_ns < measured_end_ns:
        if occupancy >= threshold:
            candidate_start = previous_ns if candidate_start is None else candidate_start
        else:
            underfill_ns += measured_end_ns - previous_ns
    if candidate_start is not None:
        candidate = (candidate_start, measured_end_ns)
        if best is None or candidate[1] - candidate[0] > best[1] - best[0]:
            best = candidate
    bounds = best if best is not None and best[1] - best[0] >= minimum_ns else None
    reason = None if bounds is not None else (
        "target_not_reached" if maximum < threshold else "steady_too_short"
    )
    return {
        "bounds_ns": bounds,
        "maximum": maximum,
        "threshold": threshold,
        "underfill_ns": underfill_ns,
        "target_concurrency": target_concurrency,
        "target_active_sessions": target_sessions,
        "diagnostics": {
            "policy": _STEADY_NAME,
            "signal": signal,
            "available": bounds is not None,
            "target": target,
            "threshold": threshold,
            "min_ratio": ratio,
            "min_duration_s": minimum_ns / 1e9,
            "start_ns": None if bounds is None else bounds[0],
            "end_ns": None if bounds is None else bounds[1],
            "reason": reason,
        },
    }


def concurrency(
    connection: sqlite3.Connection,
    trial_id: str,
    measured_bounds: tuple[int, int],
    source: str,
    bounds_ns: tuple[int, int] | None = None,
) -> float:
    _, measured_end = measured_bounds
    start, end = bounds_ns or measured_bounds
    if source == "successful_requests":
        total = connection.execute(
            "SELECT COALESCE(SUM(MAX(0, MIN(completed_ns, ?) - MAX(offered_ns, ?))), 0) "
            "FROM logical_requests WHERE trial_id=? AND phase != 'warmup' "
            "AND outcome='success' AND completed_ns IS NOT NULL",
            (end, start, trial_id),
        ).fetchone()[0]
        return float(total) / max(1, end - start)
    elif source == "requests":
        table, completed, condition = "request_results", "completed_ns", ""
    elif source == "sessions":
        table, completed, condition = "session_results", "COALESCE(completed_ns, ?)", ""
    else:
        raise ValueError(f"unknown occupancy source: {source}")
    params = (measured_end, end, start, trial_id) if source == "sessions" else (end, start, trial_id)
    total = connection.execute(
        f"SELECT COALESCE(SUM(MAX(0, MIN({completed}, ?) - MAX(started_ns, ?))), 0) "
        f"FROM {table} WHERE trial_id=? AND phase != 'warmup'{condition}", params,
    ).fetchone()[0]
    return float(total) / max(1, end - start)


def _configured_targets(
    workload_kind: str,
    workload_config: Mapping[str, object],
    signal: str | None,
    target: int | None,
) -> tuple[int | None, int | None]:
    if signal == _SIGNAL_IN_FLIGHT:
        return target, None
    if signal == _SIGNAL_SESSIONS:
        return None, target
    if workload_kind == "fixed-concurrency":
        configured = workload_config.get("concurrency")
        return (None if configured is None else int(configured), None)
    if workload_kind == "fixed-active-sessions":
        configured = workload_config.get("active_sessions")
        return (None, None if configured is None else int(configured))
    return None, None
