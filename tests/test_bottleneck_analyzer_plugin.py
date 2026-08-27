"""bottleneck-analyzer Plugin owns BottleneckAnalyzer (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.results.baseline import (
    BaselineAnalysis,
    BaselineMetric,
    BaselineSet,
    Comparability,
)
from perf_benchmark.results.findings import Finding


def test_bottleneck_analyzer_lives_in_observation_plugin_package() -> None:
    from perf_benchmark.plugins.observation.bottleneck_analyzer import analyzer

    module = inspect.getmodule(analyzer.BottleneckAnalyzer)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.observation.bottleneck_analyzer"
    ), "bottleneck-analyzer Plugin must own BottleneckAnalyzer"


def test_bottleneck_analyzer_plugin_emits_latency_finding_literal() -> None:
    from perf_benchmark.plugins.observation.bottleneck_analyzer.analyzer import (
        BottleneckAnalyzer,
    )

    result = BottleneckAnalyzer().analyze(
        BaselineAnalysis(
            "baseline-analyzer-v1",
            "formula-v1",
            BaselineSet("candidate", ("baseline",)),
            Comparability(True, {"workload": True}, ()),
            (
                BaselineMetric(
                    "ttft",
                    "p95",
                    "steady_occupancy",
                    120,
                    100,
                    20,
                    20,
                    "regressed",
                    5,
                    "lower_is_better",
                    ("metric_points:ttft",),
                ),
            ),
            evidence={"candidate": {"run_id": "run-candidate"}},
        )
    )
    finding = result.findings[0]
    assert isinstance(finding, Finding)
    assert finding.finding_type == "latency"
    assert finding.status == "available"
    assert finding.finding_id == "latency:ttft:steady_occupancy"
    assert result.provenance["algorithm"] == "bottleneck-finding-v1"
