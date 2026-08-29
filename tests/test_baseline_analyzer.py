from __future__ import annotations

import pytest

from perf_benchmark.results.baseline import BaselineAnalyzer, BaselineSet, analyze_baseline
from perf_benchmark.results.facts import RunArtifactFacts, RunArtifactKind, RunFacts
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.provenance import RunProvenance
from perf_benchmark.results.schema import ResultDatabase
from result_facts_support import STEADY_POLICY, trial_facts


def _add_trial(
    database: ResultDatabase,
    trial_id: str,
    *,
    throughput: float,
    ttft: float,
    protocol: str = "protocol-v1",
    runtime: str = "runtime-v1",
    hardware: str | None = "gpu-a",
    telemetry: str | None = "prometheus-v1",
    workload_kind: str = "fixed-concurrency",
    formula: str = FORMULA_VERSION,
) -> None:
    run_id = f"run-{trial_id}"
    ingestion = PersistedFactIngestion(database)
    facts = RunFacts(
        prepared_dataset_identity="dataset-v1",
        route_facts={"kind": "generated", "output_kind": "chat"},
        component_graph_hash=f"graph-{runtime}-{protocol}",
        provenance=RunProvenance(
            plugin_bindings=(),
            graph_hash=f"graph-{runtime}-{protocol}",
            dataset_identity="dataset-plugin-v1",
            data_fingerprint="dataset-v1",
            protocol_fingerprint=protocol,
            runtime_fingerprint=runtime,
            global_seed=7,
        ),
        diagnostics={} if telemetry is None else {"telemetry": {"identity": telemetry}},
        artifacts=(RunArtifactFacts(RunArtifactKind.PREPARED_DATASET, "dataset-v1"),),
    )
    ingestion.begin_run(
        run_id,
        effective_config={
            "metadata": {}
            if hardware is None
            else {"hardware_info": {"accelerator": hardware}}
        },
        run_facts=facts,
    )
    ingestion.begin_trial(
        trial_id,
        run_id,
        workload_kind=workload_kind,
        config={"concurrency": 8},
        trial_facts=trial_facts(),
        projection_policy={"steady": STEADY_POLICY},
    )
    ingestion.complete_trial(trial_id, diagnostics={})
    with database.connect() as connection:
        connection.execute(
            "UPDATE trials SET projection_formula_version=? WHERE trial_id=?",
            (formula, trial_id),
        )
        connection.executemany(
            "INSERT INTO metric_points(trial_id,scope,scope_id,window,metric,statistic,"
            "value,unit,formula_version) VALUES (?, 'trial', '', 'steady_occupancy', ?, 'p95', ?, ?, ?)",
            (
                (trial_id, "workload_rps", throughput, "requests/s", formula),
                (trial_id, "ttft", ttft, "s", formula),
            ),
        )


def test_multiple_historical_trials_produce_a_regression_with_auditable_evidence(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    _add_trial(database, "baseline-a", throughput=100, ttft=0.10)
    _add_trial(database, "baseline-b", throughput=120, ttft=0.12)
    _add_trial(database, "candidate", throughput=88, ttft=0.14)

    result = analyze_baseline(
        database,
        "candidate",
        ["baseline-a", "baseline-b"],
        thresholds_pct={"workload_rps": 10, "ttft": 20},
    )

    assert result.baseline_set == BaselineSet("candidate", ("baseline-a", "baseline-b"))
    assert result.comparability.comparable
    assert result.formula_identity == FORMULA_VERSION
    assert result.verdict == "regressed"
    throughput = next(item for item in result.metrics if item.metric == "workload_rps")
    assert throughput.baseline == 110
    assert throughput.difference == -22
    assert throughput.relative_change_pct == -20
    assert throughput.threshold_pct == 10
    assert throughput.quality_rule == "higher_is_better"
    assert throughput.verdict == "regressed"
    assert throughput.evidence == (
        f"metric-point:candidate:steady_occupancy:workload_rps:p95:{FORMULA_VERSION}",
        f"metric-point:baseline-a:steady_occupancy:workload_rps:p95:{FORMULA_VERSION}",
        f"metric-point:baseline-b:steady_occupancy:workload_rps:p95:{FORMULA_VERSION}",
    )


def test_incomparable_environment_is_reported_without_metric_conclusions(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    _add_trial(database, "baseline", throughput=100, ttft=0.10, hardware="gpu-a")
    _add_trial(database, "candidate", throughput=80, ttft=0.15, hardware="gpu-b")

    result = BaselineAnalyzer(database).analyze(BaselineSet("candidate", ("baseline",)))

    assert result.verdict == "incomparable"
    assert result.metrics == ()
    assert result.comparability.checks["hardware"] is False
    assert result.comparability.mismatches == ("hardware",)


@pytest.mark.parametrize(
    ("dimension", "candidate_overrides"),
    (
        ("workload", {"workload_kind": "request-rate"}),
        ("protocol", {"protocol": "protocol-v2"}),
        ("runtime", {"runtime": "runtime-v2"}),
        ("hardware", {"hardware": "gpu-b"}),
        ("telemetry", {"telemetry": "otel-v1"}),
        ("formula", {"formula": "formula-v2"}),
    ),
)
def test_each_comparability_dimension_independently_blocks_a_verdict(
    tmp_path, dimension, candidate_overrides
) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    _add_trial(database, "baseline", throughput=100, ttft=0.10)
    _add_trial(database, "candidate", throughput=80, ttft=0.15, **candidate_overrides)

    result = analyze_baseline(database, "candidate", ["baseline"])

    assert result.verdict == "incomparable"
    assert result.metrics == ()
    assert result.comparability.mismatches == (dimension,)


@pytest.mark.parametrize("dimension", ("hardware", "telemetry"))
def test_missing_required_environment_evidence_blocks_a_verdict(tmp_path, dimension) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    override = {dimension: None}
    _add_trial(database, "baseline", throughput=100, ttft=0.10, **override)
    _add_trial(database, "candidate", throughput=100, ttft=0.10, **override)

    result = analyze_baseline(database, "candidate", ["baseline"])

    assert result.verdict == "incomparable"
    assert result.comparability.mismatches == (dimension,)


def test_quality_rules_do_not_treat_failures_or_session_duration_as_improvements(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    _add_trial(database, "baseline", throughput=100, ttft=0.10)
    _add_trial(database, "candidate", throughput=100, ttft=0.10)
    with database.connect() as connection:
        connection.executemany(
            "INSERT INTO metric_points(trial_id,scope,scope_id,window,metric,statistic,"
            "value,unit,formula_version) VALUES (?, 'trial', '', 'steady_occupancy', ?, 'value', ?, ?, ?)",
            (
                ("baseline", "failed", 1, "requests", FORMULA_VERSION),
                ("candidate", "failed", 2, "requests", FORMULA_VERSION),
                ("baseline", "session_duration", 10, "ms", FORMULA_VERSION),
                ("candidate", "session_duration", 12, "ms", FORMULA_VERSION),
            ),
        )

    result = analyze_baseline(database, "candidate", ["baseline"])

    verdicts = {item.metric: item.verdict for item in result.metrics}
    assert verdicts["failed"] == "regressed"
    assert verdicts["session_duration"] == "regressed"


def test_missing_point_from_one_historical_trial_makes_metric_unavailable(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    _add_trial(database, "baseline-a", throughput=100, ttft=0.10)
    _add_trial(database, "baseline-b", throughput=120, ttft=0.12)
    _add_trial(database, "candidate", throughput=90, ttft=0.14)
    with database.connect() as connection:
        connection.execute(
            "DELETE FROM metric_points WHERE trial_id='baseline-b' AND metric='workload_rps'"
        )

    result = analyze_baseline(database, "candidate", ["baseline-a", "baseline-b"])

    throughput = next(item for item in result.metrics if item.metric == "workload_rps")
    assert throughput.verdict == "unavailable"
    assert throughput.baseline is None
    assert throughput.evidence == (
        f"metric-point:candidate:steady_occupancy:workload_rps:p95:{FORMULA_VERSION}",
        f"metric-point:baseline-a:steady_occupancy:workload_rps:p95:{FORMULA_VERSION}",
    )


def test_zero_baseline_is_unavailable_instead_of_a_regression(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    _add_trial(database, "baseline", throughput=0, ttft=0.10)
    _add_trial(database, "candidate", throughput=10, ttft=0.10)

    result = analyze_baseline(database, "candidate", ["baseline"])

    throughput = next(item for item in result.metrics if item.metric == "workload_rps")
    assert throughput.verdict == "unavailable"
    assert throughput.relative_change_pct is None
    assert result.verdict == "unavailable"


def test_analyzer_rejects_incomplete_trials_and_does_not_mutate_persisted_data(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "results.sqlite3")
    _add_trial(database, "baseline", throughput=100, ttft=0.10)
    _add_trial(database, "candidate", throughput=100, ttft=0.10)
    with database.connect() as connection:
        before = tuple(connection.iterdump())

    result = analyze_baseline(database, "candidate", ["baseline"])

    with database.connect() as connection:
        after = tuple(connection.iterdump())
        connection.execute("UPDATE trials SET status='incomplete_worker_crash' WHERE trial_id='candidate'")
    assert result.verdict == "qualified"
    assert before == after

    with pytest.raises(ValueError, match="not complete"):
        analyze_baseline(database, "candidate", ["baseline"])
