"""Read-only baseline comparison over completed persisted Trial projections."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from .formulas import FORMULA_VERSION
from .schema import ResultDatabase


ANALYZER_VERSION = "baseline-analyzer-v1"


@dataclass(frozen=True, slots=True)
class BaselineSet:
    """A candidate Trial and one or more historical Trials used as its baseline."""

    candidate_trial_id: str
    baseline_trial_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.candidate_trial_id or not self.baseline_trial_ids:
            raise ValueError("BaselineSet requires a candidate and at least one baseline Trial")
        if len(set(self.baseline_trial_ids)) != len(self.baseline_trial_ids):
            raise ValueError("BaselineSet Trial IDs must be unique")
        if self.candidate_trial_id in self.baseline_trial_ids:
            raise ValueError("candidate Trial cannot also be a baseline")


@dataclass(frozen=True, slots=True)
class Comparability:
    comparable: bool
    checks: Mapping[str, bool]
    mismatches: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BaselineMetric:
    metric: str
    statistic: str
    window: str
    candidate: float | None
    baseline: float | None
    difference: float | None
    relative_change_pct: float | None
    verdict: str
    threshold_pct: float | None
    quality_rule: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BaselineAnalysis:
    analyzer_version: str
    formula_identity: str
    baseline_set: BaselineSet
    comparability: Comparability
    metrics: tuple[BaselineMetric, ...] = ()
    verdict: str = "unavailable"
    evidence: Mapping[str, Any] = field(default_factory=dict)


class BaselineAnalyzer:
    """Compare immutable projection points without mutating the result database."""

    def __init__(self, database: ResultDatabase, *, thresholds_pct: Mapping[str, float] | None = None):
        self.database = database
        self.thresholds_pct = dict(thresholds_pct or {})

    def analyze(self, baseline_set: BaselineSet) -> BaselineAnalysis:
        if not isinstance(baseline_set, BaselineSet):
            raise TypeError("baseline analysis requires a BaselineSet")
        ids = (baseline_set.candidate_trial_id, *baseline_set.baseline_trial_ids)
        with self.database.connect() as connection:
            records = {row[0]: self._trial_record(connection, row[0]) for row in ids}
            missing = tuple(item for item, value in records.items() if value is None)
            if missing:
                raise KeyError(f"unknown Trial(s): {', '.join(missing)}")
            candidate = records[baseline_set.candidate_trial_id]
            baselines = [records[item] for item in baseline_set.baseline_trial_ids]
            comparability = _compare_context(candidate, baselines)
            formula = candidate["formula"]
            if not comparability.comparable:
                return BaselineAnalysis(
                    ANALYZER_VERSION, formula, baseline_set, comparability,
                    verdict="incomparable",
                    evidence={"candidate": candidate["evidence"], "baselines": [b["evidence"] for b in baselines]},
                )
            points = self._metric_points(connection, ids)
        baseline_values = _aggregate_baselines(points, baseline_set.baseline_trial_ids)
        metrics = tuple(
            _metric_result(key, points.get((baseline_set.candidate_trial_id, *key)), value, self.thresholds_pct.get(key[1]))
            for key, value in sorted(baseline_values.items())
        )
        verdict = "regressed" if any(item.verdict == "regressed" for item in metrics) else (
            "qualified" if metrics and all(item.verdict in {"unchanged", "improved"} for item in metrics) else "unavailable"
        )
        return BaselineAnalysis(
            ANALYZER_VERSION, formula, baseline_set, comparability, metrics, verdict,
            {"candidate": candidate["evidence"], "baselines": [b["evidence"] for b in baselines]},
        )


def analyze_baseline(
    database: ResultDatabase,
    candidate_trial_id: str,
    baseline_trial_ids: tuple[str, ...] | list[str],
    *,
    thresholds_pct: Mapping[str, float] | None = None,
) -> BaselineAnalysis:
    """Convenience entry point for CLI and plugin callers."""
    return BaselineAnalyzer(database, thresholds_pct=thresholds_pct).analyze(
        BaselineSet(candidate_trial_id, tuple(baseline_trial_ids))
    )

    @staticmethod
    def _trial_record(connection, trial_id: str) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT t.run_id,t.status,t.workload_kind,t.workload_config_json,t.prepared_dataset_identity,"
            "t.prepared_workload_identity,t.selection_policy_identity,t.projection_formula_version,"
            "r.route_facts_json,r.effective_config_json,r.provenance_json,r.diagnostics_json,r.component_graph_hash "
            "FROM trials t JOIN runs r ON r.run_id=t.run_id WHERE t.trial_id=?", (trial_id,)
        ).fetchone()
        if row is None:
            return None
        if row[1] != "completed":
            raise ValueError(f"Trial {trial_id!r} is not complete and cannot be a baseline")
        def obj(value: str) -> object:
            parsed = json.loads(value)
            return parsed
        formula = str(row[7] or FORMULA_VERSION)
        evidence = {"trial_id": trial_id, "run_id": row[0], "component_graph_hash": row[12]}
        return {"status": row[1], "workload": (row[2], obj(row[3]), row[4], row[5], row[6]),
                "protocol": obj(row[8]), "runtime": obj(row[9]), "provenance": obj(row[10]),
                "telemetry": obj(row[11]), "formula": formula, "evidence": evidence}

    @staticmethod
    def _metric_points(connection, trial_ids: tuple[str, ...]) -> dict[tuple[str, str, str, str], float | None]:
        marks = ",".join("?" for _ in trial_ids)
        return {(r[0], r[1], r[2], r[3]): (None if r[4] is None else float(r[4])) for r in connection.execute(
            f"SELECT trial_id,metric,statistic,window,value FROM metric_points WHERE scope='trial' AND trial_id IN ({marks})", trial_ids
        )}


def _context_signature(record: Mapping[str, Any]) -> dict[str, object]:
    runtime = record["runtime"]
    protocol = record["protocol"]
    telemetry = record["telemetry"]
    hardware = None
    if isinstance(runtime, Mapping):
        target = runtime.get("target")
        if isinstance(target, Mapping):
            hardware = target.get("hardware_info", target.get("hardware"))
        hardware = runtime.get("hardware_info", runtime.get("hardware", hardware))
    if hardware is None and isinstance(telemetry, Mapping):
        hardware = telemetry.get("hardware_info", telemetry.get("hardware"))
    return {"workload": record["workload"], "protocol": protocol, "runtime": runtime,
            "hardware": hardware, "telemetry": telemetry, "formula": record["formula"]}


def _compare_context(candidate: Mapping[str, Any], baselines: list[Mapping[str, Any]]) -> Comparability:
    left = _context_signature(candidate)
    checks = {key: all(_context_signature(item)[key] == left[key] for item in baselines)
              for key in ("workload", "protocol", "runtime", "hardware", "telemetry", "formula")}
    return Comparability(all(checks.values()), checks, tuple(key for key, ok in checks.items() if not ok))


def _aggregate_baselines(points, baseline_ids):
    values = {}
    for metric_id in {(m, s, w) for (trial, m, s, w) in points if trial in baseline_ids}:
        samples = [points[(trial, *metric_id)] for trial in baseline_ids if (trial, *metric_id) in points]
        present = [v for v in samples if v is not None]
        values[metric_id] = sum(present) / len(present) if present else None
    return values


def _metric_result(key, candidate, baseline, threshold):
    metric, statistic, window = key
    if candidate is None or baseline is None:
        return BaselineMetric(metric, statistic, window, candidate, baseline, None, None, "unavailable", threshold, "value_required")
    difference = candidate - baseline
    relative = None if baseline == 0 else difference / abs(baseline) * 100
    limit = float(threshold if threshold is not None else 0)
    lower_is_better = any(token in metric.lower() for token in ("ttft", "e2e", "tpot", "itl", "latency"))
    bad = (relative > limit if lower_is_better else relative < -limit)
    verdict = "regressed" if bad else ("improved" if (relative < -limit if lower_is_better else relative > limit) else "unchanged")
    return BaselineMetric(metric, statistic, window, candidate, baseline, difference, relative, verdict, threshold, "lower_is_better" if lower_is_better else "higher_is_better")


__all__ = ["ANALYZER_VERSION", "BaselineSet", "Comparability", "BaselineMetric", "BaselineAnalysis", "BaselineAnalyzer", "analyze_baseline"]
