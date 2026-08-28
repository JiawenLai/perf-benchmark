from perf_benchmark.results.baseline import (
    BaselineAnalysis,
    BaselineMetric,
    BaselineSet,
    Comparability,
)
from perf_benchmark.plugins.observation.bottleneck_analyzer.analyzer import BottleneckAnalyzer
from perf_benchmark.results.findings import Finding


def _analysis(*, comparable=True, metrics=()):
    return BaselineAnalysis(
        "baseline-analyzer-v1",
        "formula-v1",
        BaselineSet("candidate", ("baseline",)),
        Comparability(comparable, {"workload": comparable}, () if comparable else ("workload",)),
        tuple(metrics),
        evidence={"candidate": {"run_id": "run-candidate"}},
    )


def test_regression_finding_is_structured_and_traceable():
    result = BottleneckAnalyzer().analyze(
        _analysis(
            metrics=(
                BaselineMetric(
                    "ttft", "p95", "steady_occupancy", 120, 100, 20, 20, "regressed", 5,
                    "lower_is_better", ("metric_points:ttft",),
                ),
            )
        )
    )
    finding = result.findings[0]
    assert isinstance(finding, Finding)
    assert finding.finding_type == "latency"
    assert finding.status == "available"
    assert finding.trial_ids == ("candidate", "baseline")
    assert {ref.kind for ref in finding.evidence_refs} == {"metric", "fact"}
    assert result.provenance["algorithm"] == "bottleneck-finding-v1"


def test_insufficient_context_is_unavailable_instead_of_invented():
    result = BottleneckAnalyzer().analyze(_analysis(comparable=False))
    finding = result.findings[0]
    assert finding.status == "unavailable"
    assert finding.confidence == 0
    assert "incomparable" in finding.conclusion


def test_no_regression_is_explicitly_unavailable():
    result = BottleneckAnalyzer().analyze(_analysis())
    assert result.findings[0].status == "unavailable"
