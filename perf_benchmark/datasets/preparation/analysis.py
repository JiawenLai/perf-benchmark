"""Versioned, persistence-neutral Dataset Analyzer artifacts.

The artifact is deliberately a small declarative hand-off between the analyzer and
the existing preparation routes.  It contains no raw prompts or responses.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from perf_benchmark.core.provenance import canonical_hash


ANALYSIS_ARTIFACT_SCHEMA = "dataset-analysis-v1"


def build_analysis_artifact(report: Any) -> dict[str, Any]:
    """Return a stable, payload-free artifact from a DatasetStatsReport."""
    distributions = {
        name: {
            key: getattr(summary, key)
            for key in (
                "count",
                "sampled",
                "minimum",
                "maximum",
                "mean",
                "p50",
                "p90",
                "p99",
            )
        }
        for name, summary in sorted(report.distributions.items())
    }
    analysis = dict(report.analysis)
    payload: dict[str, Any] = {
        "schema_version": ANALYSIS_ARTIFACT_SCHEMA,
        "source": report.source,
        "units": report.units,
        "session_population": report.session_population,
        "distributions": distributions,
        "missing": dict(sorted(report.missing.items())),
        "analyzer": {
            "identity": str(analysis.get("plugin_identity", "canonical-dataset-provider")),
            "algorithm": str(analysis.get("algorithm", "dataset-stats-v2")),
            "config": analysis.get("config", {}),
            "input_fingerprint": analysis.get("input_fingerprint", ""),
            "features": tuple(analysis.get("features", ())),
        },
    }
    payload["artifact_identity"] = canonical_hash(payload)
    return payload


def write_analysis_artifact(report: Any, destination: str | Path) -> dict[str, Any]:
    artifact = build_analysis_artifact(report)
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(artifact, ensure_ascii=True, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return artifact


def load_analysis_artifact(source: str | Path | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(source, Mapping):
        artifact = dict(source)
    else:
        artifact = json.loads(Path(source).read_text(encoding="utf-8"))
    if not isinstance(artifact, dict):
        raise ValueError("dataset analysis artifact must be an object")
    if artifact.get("schema_version") != ANALYSIS_ARTIFACT_SCHEMA:
        raise ValueError("unsupported dataset analysis artifact schema")
    identity = artifact.get("artifact_identity")
    if not isinstance(identity, str) or identity != canonical_hash(
        {key: value for key, value in artifact.items() if key != "artifact_identity"}
    ):
        raise ValueError("dataset analysis artifact identity is invalid")
    analyzer = artifact.get("analyzer")
    if not isinstance(analyzer, Mapping) or not analyzer.get("algorithm"):
        raise ValueError("dataset analysis artifact analyzer metadata is invalid")
    return artifact


__all__ = [
    "ANALYSIS_ARTIFACT_SCHEMA",
    "build_analysis_artifact",
    "load_analysis_artifact",
    "write_analysis_artifact",
]
