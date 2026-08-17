"""Structured, read-only bottleneck findings.

The analyzer deliberately consumes :class:`BaselineAnalysis` rather than reaching
into a live worker.  This keeps findings reproducible and makes them safe for
exporters and presenters to consume as a plugin boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .baseline import BaselineAnalysis, BaselineMetric


ANALYZER_VERSION = "bottleneck-finding-v1"


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """A stable pointer to persisted evidence, never a copy of the evidence."""

    kind: str
    identity: str
    locator: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.kind or not self.identity:
            raise ValueError("evidence reference requires kind and identity")


@dataclass(frozen=True, slots=True)
class Finding:
    """One qualified or unavailable bottleneck conclusion."""

    finding_id: str
    finding_type: str
    conclusion: str
    confidence: float
    status: str
    time_window: str
    run_ids: tuple[str, ...]
    trial_ids: tuple[str, ...]
    evidence_refs: tuple[EvidenceRef, ...] = ()
    provenance: Mapping[str, object] = field(default_factory=dict)

    @property
    def type(self) -> str:
        """JSON-friendly alias for clients that use the domain name ``type``."""
        return self.finding_type

    def __post_init__(self) -> None:
        if not self.finding_id or not self.finding_type or not self.time_window:
            raise ValueError("Finding identity, type, and time window are required")
        if self.status not in {"available", "unavailable", "low-confidence"}:
            raise ValueError("Finding status must be available, unavailable, or low-confidence")
        if not 0 <= self.confidence <= 1:
            raise ValueError("Finding confidence must be between zero and one")

    def to_dict(self) -> dict[str, object]:
        """Return a stable representation for Exporter and Presenter plugins."""
        return {
            "finding_id": self.finding_id,
            "type": self.finding_type,
            "conclusion": self.conclusion,
            "confidence": self.confidence,
            "status": self.status,
            "time_window": self.time_window,
            "run_ids": self.run_ids,
            "trial_ids": self.trial_ids,
            "evidence_refs": tuple(
                {"kind": ref.kind, "identity": ref.identity, "locator": dict(ref.locator)}
                for ref in self.evidence_refs
            ),
            "provenance": dict(self.provenance),
        }


@dataclass(frozen=True, slots=True)
class BottleneckAnalysis:
    analyzer_version: str
    findings: tuple[Finding, ...]
    provenance: Mapping[str, object]


class BottleneckAnalyzer:
    """Derive conservative findings from immutable baseline comparison output."""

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
            [EvidenceRef("metric", f"{analysis.baseline_set.candidate_trial_id}:{metric.metric}:{metric.statistic}:{metric.window}",
                         {"trial_id": analysis.baseline_set.candidate_trial_id, "metric": metric.metric,
                          "statistic": metric.statistic, "window": metric.window})]
            + [EvidenceRef("fact", item, {"source": "baseline-analysis"}) for item in metric.evidence]
        )
        candidate_evidence = analysis.evidence.get("candidate", {})
        run_id = str(candidate_evidence.get("run_id", "")) if isinstance(candidate_evidence, Mapping) else ""
        return Finding(
            f"{finding_type}:{metric.metric}:{metric.window}", finding_type, conclusion,
            confidence, status, metric.window, (run_id,) if run_id else (),
            (analysis.baseline_set.candidate_trial_id, *analysis.baseline_set.baseline_trial_ids),
            refs,
            {"algorithm": ANALYZER_VERSION, "metric": metric.metric,
             "statistic": metric.statistic, "quality_rule": metric.quality_rule},
        )

    def _unavailable(self, analysis: BaselineAnalysis, conclusion: str, reason: str) -> Finding:
        candidate = analysis.baseline_set.candidate_trial_id
        run_id = str(analysis.evidence.get("candidate", {}).get("run_id", ""))
        return Finding(
            f"unavailable:{reason}:{candidate}", "bottleneck", conclusion, 0.0, "unavailable", "overall",
            (run_id,) if run_id else (), (candidate, *analysis.baseline_set.baseline_trial_ids),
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


__all__ = ["ANALYZER_VERSION", "EvidenceRef", "Finding", "BottleneckAnalysis", "BottleneckAnalyzer", "analyze_bottlenecks"]
