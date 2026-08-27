"""Structured, read-only bottleneck finding types (Chassis Host Contract outputs).

Finding rules live in the bottleneck-analyzer Observation Plugin.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .baseline import BaselineAnalysis

ANALYZER_VERSION = "bottleneck-finding-v1"


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    kind: str
    identity: str
    locator: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.kind or not self.identity:
            raise ValueError("evidence reference requires kind and identity")


@dataclass(frozen=True, slots=True)
class Finding:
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
        return self.finding_type

    def __post_init__(self) -> None:
        if not self.finding_id or not self.finding_type or not self.time_window:
            raise ValueError("Finding identity, type, and time window are required")
        if self.status not in {"available", "unavailable", "low-confidence"}:
            raise ValueError("Finding status must be available, unavailable, or low-confidence")
        if not 0 <= self.confidence <= 1:
            raise ValueError("Finding confidence must be between zero and one")

    def to_dict(self) -> dict[str, object]:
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


def __getattr__(name: str):
    if name in {"BottleneckAnalyzer", "analyze_bottlenecks"}:
        from perf_benchmark.plugins.observation.bottleneck_analyzer.analyzer import (
            BottleneckAnalyzer,
            analyze_bottlenecks,
        )

        values = {
            "BottleneckAnalyzer": BottleneckAnalyzer,
            "analyze_bottlenecks": analyze_bottlenecks,
        }
        return values[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ANALYZER_VERSION",
    "EvidenceRef",
    "Finding",
    "BottleneckAnalysis",
    "BottleneckAnalyzer",
    "analyze_bottlenecks",
]
