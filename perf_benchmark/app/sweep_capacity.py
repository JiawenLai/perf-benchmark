"""Read-only peak throughput and SLO compliance rows for console and HTML reports.

Completed rps is the persisted ``workload_rps`` (successful completions / window).
Arrival rps is the configured request rate. This module does not recompute TTFT,
ITL, TPOT, or goodput.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from perf_benchmark.pipeline.contracts.results import ResultReader
from perf_benchmark.pipeline.contracts.sweep import SweepRecord

_MEASURED = frozenset({"probe", "confirm"})
_CONFIRMED = frozenset({"boundary_confirmed", "upper_limit_passed"})
_AXIS_UNITS = {
    "max_concurrency": "requests",
    "max_active_sessions": "sessions",
    "request_rate": "req/s",
    "session_rate": "sessions/s",
}

NOTE = (
    "Peak throughput and SLO compliance are separate points. "
    "Completed rps is successful completions divided by the measurement window "
    "(GuideLLM Req). Arrival rps is the configured request rate, written constant@x "
    "for constant open-loop arrivals, and is not a completion rate. "
    "Closed-loop sweeps have no arrival target. "
    "Completed rps on these two points is the minimum across repetitions. "
    "Peak is the maximum completed rps among load-valid points already measured; "
    "a short window, ramp-up, or a search that stops at the SLO boundary can understate "
    "an unconstrained saturation peak. Compliance is the highest load-valid point that "
    "passed the configured sweep SLO rules, including a goodput attainment rate when "
    "that rule is present. TTFT, ITL, and TPOT formulas are unchanged."
)


@dataclass(frozen=True, slots=True)
class ArrivalRate:
    rps: float | None
    label: str
    reason: str | None


@dataclass(frozen=True, slots=True)
class CapacityPoint:
    role: str
    axis: str
    axis_value: int | float | None
    axis_unit: str | None
    arrival: ArrivalRate
    completed_rps: float | None
    completed_reason: str | None
    selection: str


@dataclass(frozen=True, slots=True)
class _Measured:
    value: int | float
    status: str
    established: bool
    arrival: ArrivalRate
    completed_rps: float | None
    completed_reason: str | None


@dataclass(frozen=True, slots=True)
class SweepCapacity:
    axis: str
    search_status: str
    peak: CapacityPoint
    compliance: CapacityPoint
    note: str = NOTE


def format_rate(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):.6g}"


def describe_arrival(
    profile: Mapping[str, object] | None,
    *,
    axis_name: str | None = None,
    axis_value: object = None,
    window: str = "overall",
) -> ArrivalRate:
    """Configured arrival rate. ``constant@x`` is not completed throughput."""
    profile = profile or {}
    if window != "hold" and isinstance(profile.get("load"), Mapping) and profile["load"]["ramp_up_s"] > 0:
        return ArrivalRate(None, "n/a", "ramped_arrival")
    rate = profile.get("target_request_rate")
    if rate is None and axis_name == "request_rate":
        rate = axis_value
    numeric = isinstance(rate, (int, float)) and not isinstance(rate, bool)
    if not numeric or not math.isfinite(float(rate)):
        return ArrivalRate(None, "n/a", "no_arrival_target")
    distribution = profile.get("arrival_distribution") or "constant"
    if not isinstance(distribution, str) or not distribution:
        distribution = "constant"
    return ArrivalRate(float(rate), f"{distribution}@{format_rate(float(rate))}", None)


def sweep_capacity(results: ResultReader, run_id: str) -> SweepCapacity | None:
    records = results.sweep_records(run_id)
    if not records:
        return None
    final = records[-1]
    window = _window(records)
    measured = [
        record for record in records if record.phase in _MEASURED and record.value is not None
    ]
    trials = {trial["trial_id"]: trial for trial in results.trials(run_id)}
    grouped: dict[int | float, list[SweepRecord]] = {}
    for record in measured:
        grouped.setdefault(record.value, []).append(record)
    points = [
        _measured_point(value, rows, trials, results, run_id, window, final.axis)
        for value, rows in grouped.items()
    ]
    return SweepCapacity(
        final.axis,
        final.status,
        _peak(final.axis, points),
        _compliance(final, points),
    )


def _window(records: Sequence[SweepRecord]) -> str:
    for record in records:
        definition = record.definition
        if not isinstance(definition, Mapping):
            continue
        slo = definition.get("slo")
        if isinstance(slo, Mapping) and isinstance(slo.get("window"), str) and slo["window"]:
            return slo["window"]
    return "overall"


def _same(left: object, right: object) -> bool:
    if (
        isinstance(left, (int, float))
        and isinstance(right, (int, float))
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    ):
        return math.isclose(float(left), float(right), rel_tol=0, abs_tol=1e-9)
    return left == right


def _completed(results: ResultReader, run_id: str, trial_id: str, window: str) -> float | None:
    metrics = results.metric_points(
        run_id, scope="trial", scope_id=trial_id, window=window, names=("workload_rps",),
    )
    point = metrics.get("workload_rps")
    if point is None or point.get("availability") != "available":
        return None
    meta = point.get("statistic_metadata", {}).get("value", {})
    if meta and meta.get("availability") != "available":
        return None
    value = point.get("statistics", {}).get("value")
    numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
    if not numeric or not math.isfinite(float(value)):
        return None
    return float(value)


def _measured_point(value, rows, trials, results, run_id, window, axis) -> _Measured:
    statuses = {row.status for row in rows}
    validity = [item for row in rows for item in row.validity]
    established = (
        statuses <= {"pass", "fail"}
        and len(statuses) == 1
        and bool(validity)
        and all(item.status == "pass" for item in validity)
    )
    trial_ids = tuple(dict.fromkeys(trial_id for row in rows for trial_id in row.trial_ids))
    profiles = [
        trials[trial_id].get("load_profile") or {}
        for trial_id in trial_ids
        if trial_id in trials
    ]
    arrivals = [
        describe_arrival(profile, axis_name=axis, axis_value=value, window=window) for profile in profiles
    ] or [describe_arrival(None, axis_name=axis, axis_value=value)]
    arrival = arrivals[0]
    if len({item.label for item in arrivals}) != 1:
        arrival = ArrivalRate(None, "n/a", "mixed_arrival_targets")
    completed_values = []
    missing = False
    for trial_id in trial_ids:
        completed = _completed(results, run_id, trial_id, window)
        if completed is None:
            missing = True
        else:
            completed_values.append(completed)
    if not established or missing or not completed_values:
        completed = None
    else:
        completed = min(completed_values)
    if not established:
        reason = "load_not_established"
    elif completed is None:
        reason = "completed_rps_not_recorded"
    else:
        reason = None
    return _Measured(
        value,
        next(iter(statuses)) if len(statuses) == 1 else "mixed",
        established,
        arrival,
        completed,
        reason,
    )


def _blank(role: str, axis: str, selection: str, completed_reason: str) -> CapacityPoint:
    return CapacityPoint(
        role,
        axis,
        None,
        _AXIS_UNITS.get(axis),
        ArrivalRate(None, "n/a", "no_arrival_target"),
        None,
        completed_reason,
        selection,
    )


def _from_measured(role: str, axis: str, point: _Measured, selection: str) -> CapacityPoint:
    return CapacityPoint(
        role,
        axis,
        point.value,
        _AXIS_UNITS.get(axis),
        point.arrival,
        point.completed_rps,
        point.completed_reason,
        selection,
    )


def _peak(axis: str, points: Sequence[_Measured]) -> CapacityPoint:
    candidates = [point for point in points if point.established and point.completed_rps is not None]
    if not candidates:
        return _blank("peak_throughput", axis, "unavailable", "no_load_valid_completed_rps")
    chosen = max(candidates, key=lambda point: (point.completed_rps, point.value))
    return _from_measured("peak_throughput", axis, chosen, "observed_max_completed_rps")


def _compliance(final: SweepRecord, points: Sequence[_Measured]) -> CapacityPoint:
    if final.lower is None:
        return _blank("slo_compliance", final.axis, "unavailable", "no_passing_point")
    point = next((item for item in points if _same(item.value, final.lower)), None)
    if point is None or not point.established or point.status != "pass":
        return _blank("slo_compliance", final.axis, "unavailable", "passing_point_not_established")
    if final.status in _CONFIRMED:
        selection = "confirmed_passing"
    elif final.status == "completed":
        selection = "highest_measured_passing"
    else:
        selection = "observed_passing_unconfirmed"
    return _from_measured("slo_compliance", final.axis, point, selection)
