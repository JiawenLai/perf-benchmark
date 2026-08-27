"""Bottleneck finding rules owned by the bottleneck-analyzer Observation Plugin."""

from __future__ import annotations

from typing import Mapping

from perf_benchmark.results.baseline import BaselineAnalysis, BaselineMetric
from perf_benchmark.results.findings import (
    ANALYZER_VERSION,
    BottleneckAnalysis,
    EvidenceRef,
    Finding,
)


class BottleneckAnalyzer:
    def __init__(self, *, thresholds_pct: Mapping[str, float] | None = None) -> None:
        self.thresholds_pct = dict(thresholds_pct or {})

    def analyze(self, analysis: BaselineAnalysis) -> BottleneckAnalysis:
        if not isinstance(analysis, BaselineAnalysis):
            raise TypeError("bottleneck analysis requires a BaselineAnalysis")
        provenance = {
            "algorithm": ANALYZER_VERSION,
            "config": {"thresholds_pct": dict(self.thresholds_pct)},
            "baseline_analyzer": analysis.analyzer_version,
            "formula_identity": analysis.formula_identity,
        }
        if not analysis.comparability.comparable:
            finding = self._unavailable(
                analysis,
                "inputs are incomparable; no bottleneck conclusion can be established",
                "incomparable_context",
            )
            return BottleneckAnalysis(ANALYZER_VERSION, (finding,), provenance)
        findings = tuple(
            self._metric_finding(analysis, metric)
            for metric in analysis.metrics
            if metric.verdict == "regressed"
        )
        if not findings:
            findings = (
                self._unavailable(
                    analysis, "no regressed metric has sufficient evidence", "no_regression"
                ),
            )
        return BottleneckAnalysis(ANALYZER_VERSION, findings, provenance)

    def _metric_finding(self, analysis: BaselineAnalysis, metric: BaselineMetric) -> Finding:
        confidence = 0.85 if metric.candidate is not None and metric.baseline is not None else 0.0
        status = "available" if confidence else "unavailable"
        if confidence and not metric.evidence:
            confidence, status = 0.45, "low-confidence"
        finding_type = _classify_metric(metric.metric)
        conclusion = (
            f"{metric.metric} {metric.verdict} ({metric.relative_change_pct:.2f}% relative change)"
            if metric.relative_change_pct is not None
            else f"{metric.metric} regression is unavailable"
        )
        refs = tuple(
            [
                EvidenceRef(
                    "metric",
                    f"{analysis.baseline_set.candidate_trial_id}:{metric.metric}:{metric.statistic}:{metric.window}",
                    {
                        "trial_id": analysis.baseline_set.candidate_trial_id,
                        "metric": metric.metric,
                        "statistic": metric.statistic,
                        "window": metric.window,
                    },
                )
            ]
            + [EvidenceRef("fact", item, {"source": "baseline-analysis"}) for item in metric.evidence]
        )
        candidate_evidence = analysis.evidence.get("candidate", {})
        run_id = (
            str(candidate_evidence.get("run_id", ""))
            if isinstance(candidate_evidence, Mapping)
            else ""
        )
        return Finding(
            f"{finding_type}:{metric.metric}:{metric.window}",
            finding_type,
            conclusion,
            confidence,
            status,
            metric.window,
            (run_id,) if run_id else (),
            (analysis.baseline_set.candidate_trial_id, *analysis.baseline_set.baseline_trial_ids),
            refs,
            {
                "algorithm": ANALYZER_VERSION,
                "metric": metric.metric,
                "statistic": metric.statistic,
                "quality_rule": metric.quality_rule,
            },
        )

    def _unavailable(self, analysis: BaselineAnalysis, conclusion: str, reason: str) -> Finding:
        candidate = analysis.baseline_set.candidate_trial_id
        run_id = str(analysis.evidence.get("candidate", {}).get("run_id", ""))
        return Finding(
            f"unavailable:{reason}:{candidate}",
            "bottleneck",
            conclusion,
            0.0,
            "unavailable",
            "overall",
            (run_id,) if run_id else (),
            (candidate, *analysis.baseline_set.baseline_trial_ids),
            (EvidenceRef("fact", reason, {"source": "baseline-analysis"}),),
            {"algorithm": ANALYZER_VERSION, "reason": reason},
        )


def _classify_metric(metric: str) -> str:
    name = metric.lower()
    if any(token in name for token in ("queue", "wait", "saturation", "occupancy", "capacity")):
        return "queue-saturation"
    if any(token in name for token in ("ttft", "tpot", "itl", "latency", "duration")):
        return "latency"
    if any(token in name for token in ("throughput", "token_rate", "goodput")):
        return "throughput"
    if any(token in name for token in ("error", "failure", "reject", "expired")):
        return "error-rate"
    return "metric-regression"


def analyze_bottlenecks(
    analysis: BaselineAnalysis, *, thresholds_pct: Mapping[str, float] | None = None
) -> BottleneckAnalysis:
    return BottleneckAnalyzer(thresholds_pct=thresholds_pct).analyze(analysis)


__all__ = ["BottleneckAnalyzer", "analyze_bottlenecks"]
