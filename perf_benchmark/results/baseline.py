from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from .formulas import FORMULA_VERSION
from .schema import ResultDatabase


ANALYZER_VERSION = "baseline-analyzer-v1"
_LOWER_IS_BETTER = frozenset(
    (
        "failed rejected expired ttft tpot itl e2e session_duration "
        "session_first_turn_ttft session_subsequent_turn_ttft retries sessions_failed "
        "session_incomplete_count unmet_permits underfill_duration_s"
    ).split()
)
_HIGHER_IS_BETTER = frozenset(
    (
        "succeeded success_rate goodput_qualified workload_rps goodput_rate "
        "goodput_percentage workload_prompt workload_new_prompt workload_cached_prompt "
        "workload_completion workload_total prefill_throughput decode_throughput "
        "sessions_completed session_completed_turns_total session_success_rate"
    ).split()
)


@dataclass(frozen=True, slots=True)
class BaselineSet:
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
    def __init__(self, database: ResultDatabase, *, thresholds_pct: Mapping[str, float] | None = None):
        self.database = database
        self.thresholds_pct = {
            str(metric): float(threshold) for metric, threshold in (thresholds_pct or {}).items()
        }
        if any(not math.isfinite(value) or value < 0 for value in self.thresholds_pct.values()):
            raise ValueError("baseline regression thresholds must be finite and non-negative")

    def analyze(self, baseline_set: BaselineSet) -> BaselineAnalysis:
        if not isinstance(baseline_set, BaselineSet):
            raise TypeError("baseline analysis requires a BaselineSet")
        ids = (baseline_set.candidate_trial_id, *baseline_set.baseline_trial_ids)
        with self.database.connect() as connection:
            records = {trial_id: self._trial_record(connection, trial_id) for trial_id in ids}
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
            _metric_result(
                key,
                points.get((baseline_set.candidate_trial_id, *key)),
                value,
                self.thresholds_pct.get(key[0]),
                baseline_set,
                formula,
                points,
            )
            for key, value in sorted(baseline_values.items())
        )
        verdict = "regressed" if any(item.verdict == "regressed" for item in metrics) else (
            "qualified" if metrics and all(item.verdict in {"unchanged", "improved"} for item in metrics) else "unavailable"
        )
        return BaselineAnalysis(
            ANALYZER_VERSION, formula, baseline_set, comparability, metrics, verdict,
            {"candidate": candidate["evidence"], "baselines": [b["evidence"] for b in baselines]},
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
        route, config, provenance, diagnostics = (
            obj(row[8]), obj(row[9]), obj(row[10]), obj(row[11])
        )
        formula = str(row[7] or FORMULA_VERSION)
        context = _comparison_context(
            workload=(row[2], obj(row[3]), row[4], row[5], row[6]),
            route=route,
            config=config,
            provenance=provenance,
            diagnostics=diagnostics,
            formula=formula,
        )
        evidence = {
            "trial_id": trial_id,
            "run_id": row[0],
            "component_graph_hash": row[12],
            "comparison_context": context,
        }
        return {**context, "evidence": evidence}

    @staticmethod
    def _metric_points(connection, trial_ids: tuple[str, ...]) -> dict[tuple[str, str, str, str], float | None]:
        marks = ",".join("?" for _ in trial_ids)
        return {(r[0], r[1], r[2], r[3]): (None if r[4] is None else float(r[4])) for r in connection.execute(
            f"SELECT trial_id,metric,statistic,window,value FROM metric_points WHERE scope='trial' AND trial_id IN ({marks})", trial_ids
        )}

def analyze_baseline(
    database: ResultDatabase,
    candidate_trial_id: str,
    baseline_trial_ids: tuple[str, ...] | list[str],
    *,
    thresholds_pct: Mapping[str, float] | None = None,
) -> BaselineAnalysis:
    return BaselineAnalyzer(database, thresholds_pct=thresholds_pct).analyze(
        BaselineSet(candidate_trial_id, tuple(baseline_trial_ids))
    )


def _comparison_context(
    *,
    workload: object,
    route: object,
    config: object,
    provenance: object,
    diagnostics: object,
    formula: str,
) -> dict[str, object]:
    provenance = provenance if isinstance(provenance, Mapping) else {}
    config = config if isinstance(config, Mapping) else {}
    diagnostics = diagnostics if isinstance(diagnostics, Mapping) else {}
    metadata = config.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    hardware = metadata.get("hardware_info")
    if hardware is None:
        hardware = diagnostics.get("hardware_info", diagnostics.get("hardware"))
    telemetry = diagnostics.get("telemetry")
    if telemetry is None:
        telemetry = diagnostics.get("plugins")
    return {
        "workload": workload,
        "protocol": provenance.get("protocol_fingerprint", route),
        "runtime": provenance.get("runtime_fingerprint"),
        "hardware": hardware,
        "telemetry": telemetry,
        "formula": formula,
    }


def _compare_context(candidate: Mapping[str, Any], baselines: list[Mapping[str, Any]]) -> Comparability:
    checks = {key: candidate[key] not in (None, "", (), {}) and all(item[key] == candidate[key] for item in baselines)
              for key in ("workload", "protocol", "runtime", "hardware", "telemetry", "formula")}
    return Comparability(all(checks.values()), checks, tuple(key for key, ok in checks.items() if not ok))


def _aggregate_baselines(points, baseline_ids):
    values = {}
    for metric_id in {(m, s, w) for (trial, m, s, w) in points if trial in baseline_ids}:
        samples = [points.get((trial, *metric_id)) for trial in baseline_ids]
        values[metric_id] = sum(samples) / len(samples) if all(value is not None for value in samples) else None
    return values


def _metric_result(key, candidate, baseline, threshold, baseline_set, formula, points):
    metric, statistic, window = key
    limit = float(threshold if threshold is not None else 0)
    evidence = tuple(
        f"metric-point:{trial_id}:{window}:{metric}:{statistic}:{formula}"
        for trial_id in (baseline_set.candidate_trial_id, *baseline_set.baseline_trial_ids)
        if (trial_id, *key) in points
    )
    if candidate is None or baseline is None:
        return BaselineMetric(metric, statistic, window, candidate, baseline, None, None, "unavailable", limit, "value_required", evidence)
    difference = candidate - baseline
    relative = None if baseline == 0 else difference / abs(baseline) * 100
    if relative is None:
        return BaselineMetric(metric, statistic, window, candidate, baseline, difference, None, "unavailable", limit, "nonzero_baseline_required", evidence)
    if metric not in _LOWER_IS_BETTER | _HIGHER_IS_BETTER:
        return BaselineMetric(metric, statistic, window, candidate, baseline, difference, relative, "unavailable", limit, "quality_rule_required", evidence)
    lower_is_better = metric in _LOWER_IS_BETTER
    bad = (relative > limit if lower_is_better else relative < -limit)
    verdict = "regressed" if bad else ("improved" if (relative < -limit if lower_is_better else relative > limit) else "unchanged")
    return BaselineMetric(metric, statistic, window, candidate, baseline, difference, relative, verdict, limit, "lower_is_better" if lower_is_better else "higher_is_better", evidence)


__all__ = ["ANALYZER_VERSION", "BaselineSet", "Comparability", "BaselineMetric", "BaselineAnalysis", "BaselineAnalyzer", "analyze_baseline"]
