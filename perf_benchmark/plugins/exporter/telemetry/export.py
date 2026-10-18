"""Build the telemetry snapshot hung off a finished Run.

TelemetryExport = {
    mount: "exporter.telemetry",
    run: {run_id, name, status, trial_count, session_count, turn_count},
    trials: [{
        trial_id, name, ordinal, status,
        comparison: {group_id, axis_name, axis_value, axis_unit} | null,
        window: "overall",
        metrics: {<metric>: {
            unit, formula_version, availability, unavailable_reason, source,
            statistics: {<statistic>: value | null},
            statistic_metadata: {<statistic>: {
                unit, availability, unavailable_reason, source,
                valid_sample_count, expected_sample_count, missing_sample_count,
            }},
        }},
    }],
}
"""

from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict

import orjson

from perf_benchmark.pipeline.contracts.results import ResultReader, TrialRecord

MOUNT = "exporter.telemetry"
WINDOW = "overall"

_METRIC_FIELDS = (
    "unit",
    "formula_version",
    "availability",
    "unavailable_reason",
    "source",
)
_STATISTIC_FIELDS = (
    "unit",
    "availability",
    "unavailable_reason",
    "source",
    "valid_sample_count",
    "expected_sample_count",
    "missing_sample_count",
)


class TelemetryRun(TypedDict):
    run_id: str
    name: str
    status: str
    trial_count: int
    session_count: int
    turn_count: int


class TelemetryComparison(TypedDict):
    group_id: str
    axis_name: str
    axis_value: int | float | str
    axis_unit: str | None


class TelemetryStatistic(TypedDict):
    unit: str
    availability: str
    unavailable_reason: str | None
    source: str | None
    valid_sample_count: int | None
    expected_sample_count: int | None
    missing_sample_count: int | None


class TelemetryMetric(TypedDict):
    unit: str
    formula_version: str
    availability: str
    unavailable_reason: str | None
    source: str | None
    statistics: dict[str, float | None]
    statistic_metadata: dict[str, TelemetryStatistic]


class TelemetryTrial(TypedDict):
    trial_id: str
    name: str
    ordinal: int
    status: str
    comparison: TelemetryComparison | None
    window: str
    metrics: dict[str, TelemetryMetric]


class TelemetryExport(TypedDict):
    mount: str
    run: TelemetryRun
    trials: list[TelemetryTrial]


def build_export(run_id: str, results: ResultReader) -> TelemetryExport:
    """Project committed summary facts. Values stay null when a metric is unavailable."""
    summary = results.summary(run_id)
    trials = [
        _trial(run_id, trial, results)
        for trial in results.trials(run_id)
    ]
    return {
        "mount": MOUNT,
        "run": {
            "run_id": summary["run_id"],
            "name": summary["name"],
            "status": summary["status"],
            "trial_count": summary["trial_count"],
            "session_count": summary["session_count"],
            "turn_count": summary["turn_count"],
        },
        "trials": trials,
    }


def write_export(run_id: str, results: ResultReader, path: Path) -> None:
    payload = orjson.dumps(build_export(run_id, results), option=orjson.OPT_INDENT_2)
    if not payload.endswith(b"\n"):
        payload += b"\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=".telemetry-", suffix=".json", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        temporary.replace(path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _trial(run_id: str, trial: TrialRecord, results: ResultReader) -> TelemetryTrial:
    points = results.metric_points(
        run_id,
        scope="trial",
        scope_id=trial["trial_id"],
        window=WINDOW,
    )
    return {
        "trial_id": trial["trial_id"],
        "name": trial["name"],
        "ordinal": trial["ordinal"],
        "status": trial["status"],
        "comparison": _comparison(trial.get("comparison")),
        "window": WINDOW,
        "metrics": {name: _metric(points[name]) for name in sorted(points)},
    }


def _comparison(value: dict | None) -> TelemetryComparison | None:
    if value is None:
        return None
    return {
        "group_id": value["group_id"],
        "axis_name": value["axis_name"],
        "axis_value": value["axis_value"],
        "axis_unit": value["axis_unit"],
    }


def _metric(record: dict) -> TelemetryMetric:
    metadata = record["statistic_metadata"]
    return {
        **{field: record[field] for field in _METRIC_FIELDS},
        "statistics": {
            name: record["statistics"][name] for name in sorted(record["statistics"])
        },
        "statistic_metadata": {
            name: {field: metadata[name][field] for field in _STATISTIC_FIELDS}
            for name in sorted(metadata)
        },
    }
