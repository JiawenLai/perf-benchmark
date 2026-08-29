from __future__ import annotations

from result_facts_support import STEADY_POLICY, run_facts, trial_facts

import json

import pytest

from perf_benchmark.config import ClosedLoopTrialsConfig
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.repetitions import aggregate_repetitions
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.run_projection import complete_run_projection


def _point_database(tmp_path, values, *, unqualified=()):
    database = ResultDatabase(tmp_path / "repetitions.db")
    facts = PersistedFactIngestion(database)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    for index, value in enumerate(values, 1):
        trial_id = f"run-point-0001-rep-{index:03d}"
        facts.begin_trial(
            trial_id,
            "run",
            workload_kind="fixed-concurrency",
            config={"concurrency": 1},
            projection_policy={
                "steady": STEADY_POLICY,
                "sweep_point_id": "run-point-0001",
                "repetition_index": index,
            },
            trial_facts=trial_facts(),
        )
        with database.connect() as connection:
            connection.execute(
                "UPDATE trials SET status='completed' WHERE trial_id=?", (trial_id,)
            )
            qualified = float(index not in unqualified)
            connection.executemany(
                "INSERT INTO metric_points("
                "trial_id, scope, scope_id, window, metric, statistic, value, unit, "
                "formula_version) VALUES (?, 'trial', '', 'overall', ?, ?, ?, ?, ?)",
                (
                    (trial_id, "request_throughput", "value", value, "req/s", FORMULA_VERSION),
                    (trial_id, "capacity_qualified", "value", qualified, "boolean", FORMULA_VERSION),
                    (trial_id, "sweep_qualified", "value", qualified, "boolean", FORMULA_VERSION),
                ),
            )
    return database


def test_repetition_defaults_and_validation() -> None:
    config = ClosedLoopTrialsConfig(concurrencies=(1,), measured_candidates_count=1)
    assert config.repetitions == 1
    with pytest.raises(ValueError, match="extra"):
        ClosedLoopTrialsConfig(
            concurrencies=(1,), measured_candidates_count=1, min_valid_repetitions=3
        )


def test_point_aggregation_persists_robust_statistics_and_bootstrap_ci(tmp_path) -> None:
    database = _point_database(tmp_path, [10, 11, 100])
    aggregate_repetitions(
        database, "run", expected_repetitions=3
    )
    complete_run_projection(database, "run")
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT statistic, value FROM metric_points WHERE scope='sweep-point' "
            "AND metric='request_throughput'"
        ).fetchall()
    values = dict(rows)
    assert values["value_median"] == 11
    assert values["value_mean"] == pytest.approx(121 / 3)
    assert values["value_mad"] == 1
    assert "value_bootstrap_median_ci_lower" in values
    assert "value_bootstrap_median_ci_upper" in values

    html_path = ReportService(database.path).export_comparison(
        ("run",), "html", tmp_path / "sweep.html"
    )
    rendered = html_path.read_text(encoding="utf-8")
    assert "Sweep Point robust evidence" in rendered
    assert "Trial Statistics" in rendered
    assert "run-point-0001" in rendered
    assert "run-point-0001-rep-001" in rendered
    assert "value_median" in rendered

    complete_run_projection(database, "run", ("mysql",))
    with database.connect() as connection:
        payload = json.loads(connection.execute(
            "SELECT payload_json FROM result_outbox WHERE kind='mysql'"
        ).fetchone()[0])
    assert "manifest" not in payload
    assert payload["run"]["effective_config"] == {}
    assert "run_facts" in payload
    assert payload["trials"][0]["selection"]["allocation_hash"] == "allocation-1"
    assert any(
        point["metric"] == "request_throughput"
        and point["statistic"] == "value_median"
        and point["valid_sample_count"] == 3
        for point in payload["sweep_points"]
    )


def test_remote_projection_streams_typed_sweep_facts_in_bounded_chunks(
    tmp_path, monkeypatch
) -> None:
    database = _point_database(tmp_path, [10, 11, 12])
    aggregate_repetitions(
        database, "run", expected_repetitions=3
    )
    monkeypatch.setattr("perf_benchmark.results.run_projection.REMOTE_OUTBOX_CHUNK_BYTES", 1)

    complete_run_projection(database, "run", ("mysql",))

    with database.connect() as connection:
        payload = json.loads(
            connection.execute("SELECT payload_json FROM result_outbox").fetchone()[0]
        )
    assert payload["sweep_points"]
    assert all(point["point_id"] == "run-point-0001" for point in payload["sweep_points"])


@pytest.mark.parametrize(
    "limit_name",
    ("MAX_REMOTE_SWEEP_POINT_FACTS", "MAX_REMOTE_SWEEP_POINT_BYTES"),
)
def test_remote_projection_rejects_unbounded_sweep_point_payload(
    tmp_path, monkeypatch, limit_name
) -> None:
    database = _point_database(tmp_path, [10, 11, 12])
    aggregate_repetitions(
        database, "run", expected_repetitions=3
    )
    monkeypatch.setattr(f"perf_benchmark.results.run_projection.{limit_name}", 1)

    with pytest.raises(ValueError, match="bounded payload envelope"):
        complete_run_projection(database, "run", ("mysql",))

    with database.connect() as connection:
        assert connection.execute("SELECT status FROM runs").fetchone() == ("running",)
        assert connection.execute("SELECT COUNT(*) FROM result_outbox").fetchone() == (0,)


def test_remote_projection_rejects_invalid_typed_sweep_point_evidence(tmp_path) -> None:
    database = _point_database(tmp_path, [10, 11, 12])
    aggregate_repetitions(
        database, "run", expected_repetitions=3
    )
    with database.connect() as connection:
        connection.execute(
            "UPDATE metric_points SET formula_version='unsupported' "
            "WHERE scope='sweep-point' AND metric='request_throughput'"
        )

    with pytest.raises(ValueError, match="unsupported Sweep Point evidence formula"):
        complete_run_projection(database, "run", ("mysql",))

    with database.connect() as connection:
        assert connection.execute("SELECT status FROM runs").fetchone() == ("running",)
        assert connection.execute("SELECT COUNT(*) FROM result_outbox").fetchone() == (0,)


@pytest.mark.parametrize(
    ("limit_name", "message"),
    (
        ("MAX_REMOTE_TRIALS", "trials"),
        ("MAX_REMOTE_TRIAL_BYTES", "trial bytes"),
    ),
)
def test_remote_projection_rejects_unbounded_trial_payload_before_materializing(
    tmp_path, monkeypatch, limit_name, message
) -> None:
    database = _point_database(tmp_path, [10, 11, 12])
    monkeypatch.setattr(f"perf_benchmark.results.run_projection.{limit_name}", 1)

    with pytest.raises(ValueError, match=message):
        complete_run_projection(database, "run", ("mysql",))

    with database.connect() as connection:
        assert connection.execute("SELECT status FROM runs").fetchone() == ("running",)
        assert connection.execute("SELECT COUNT(*) FROM result_outbox").fetchone() == (0,)


def test_point_qualification_excludes_unqualified_repetitions(tmp_path) -> None:
    database = _point_database(tmp_path, [10, 20, 30], unqualified=(2,))
    aggregate_repetitions(
        database, "run", expected_repetitions=3
    )
    with database.connect() as connection:
        rows = dict(
            connection.execute(
                "SELECT metric, value FROM metric_points WHERE scope='sweep-point' "
                "AND metric LIKE 'repetition_%'"
            )
        )
    assert rows == {
        "repetition_valid": 2,
        "repetition_expected": 3,
        "repetition_failed": 1,
        "repetition_qualified": 0,
    }


def test_point_qualification_counts_missing_repetitions_as_failed(tmp_path) -> None:
    database = _point_database(tmp_path, [10, 20])

    aggregate_repetitions(database, "run", expected_repetitions=3)

    with database.connect() as connection:
        rows = dict(
            connection.execute(
                "SELECT metric, value FROM metric_points WHERE scope='sweep-point' "
                "AND metric LIKE 'repetition_%'"
            )
        )
    assert rows == {
        "repetition_valid": 2,
        "repetition_expected": 3,
        "repetition_failed": 1,
        "repetition_qualified": 0,
    }


@pytest.mark.parametrize(
    ("metric", "reason"),
    (
        ("steady_state_available", "unavailable_steady_window"),
        ("client_healthy", "client_unhealthy"),
    ),
)
def test_point_qualification_reports_specific_invalid_trial_reason(tmp_path, metric, reason) -> None:
    database = _point_database(tmp_path, [10, 20, 30], unqualified=(3,))
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, statistic, "
            "value, unit, formula_version) VALUES "
            "('run-point-0001-rep-003', 'trial', '', 'overall', ?, 'value', 0, 'boolean', ?)",
            (metric, FORMULA_VERSION),
        )

    aggregate_repetitions(database, "run", expected_repetitions=3)

    with database.connect() as connection:
        observed = connection.execute(
            "SELECT unavailable_reason FROM metric_points WHERE scope='sweep-point' "
            "AND metric='repetition_qualified'"
        ).fetchone()[0]
    assert observed == reason


def test_each_point_metric_enforces_its_own_sample_minimum(tmp_path) -> None:
    database = _point_database(tmp_path, [10, 20, 30])
    with database.connect() as connection:
        connection.execute(
            "DELETE FROM metric_points WHERE metric='request_throughput' "
            "AND trial_id != 'run-point-0001-rep-001'"
        )
        for repetition in range(1, 4):
            policy = {
                "sweep_point_id": "run-point-0001",
                "repetition_index": repetition,
                "slo": [
                    {
                        "metric": "request_throughput",
                        "statistic": "value",
                        "operator": ">=",
                        "threshold": 1,
                    }
                ],
            }
            connection.execute(
                "UPDATE trials SET projection_policy_json=? WHERE trial_id=?",
                (json.dumps(policy), f"run-point-0001-rep-{repetition:03d}"),
            )

    aggregate_repetitions(
        database, "run", expected_repetitions=3
    )

    with database.connect() as connection:
        metric = connection.execute(
            "SELECT value, availability, unavailable_reason, valid_sample_count, "
            "expected_sample_count, missing_sample_count FROM metric_points "
            "WHERE scope='sweep-point' AND metric='request_throughput' "
            "AND statistic='value_median'"
        ).fetchone()
        point = connection.execute(
            "SELECT value, unavailable_reason FROM metric_points "
            "WHERE scope='sweep-point' AND metric='repetition_qualified'"
        ).fetchone()

    assert metric == (None, "unavailable", "insufficient_metric_samples", 1, 3, 2)
    assert point == (0.0, "missing_required_metric")


def test_required_metric_absent_from_every_repetition_has_unavailable_evidence(
    tmp_path,
) -> None:
    database = _point_database(tmp_path, [10, 20, 30])
    with database.connect() as connection:
        connection.execute("DELETE FROM metric_points WHERE metric='request_throughput'")
        for repetition in range(1, 4):
            policy = {
                "sweep_point_id": "run-point-0001",
                "repetition_index": repetition,
                "slo": [
                    {
                        "metric": "request_throughput",
                        "statistic": "value",
                        "operator": ">=",
                        "threshold": 1,
                    }
                ],
            }
            connection.execute(
                "UPDATE trials SET projection_policy_json=? WHERE trial_id=?",
                (json.dumps(policy), f"run-point-0001-rep-{repetition:03d}"),
            )

    aggregate_repetitions(database, "run", expected_repetitions=3)

    with database.connect() as connection:
        metric = connection.execute(
            "SELECT value, unit, availability, unavailable_reason, valid_sample_count, "
            "expected_sample_count, missing_sample_count FROM metric_points "
            "WHERE scope='sweep-point' AND metric='request_throughput' "
            "AND statistic='value_median'"
        ).fetchone()
    assert metric == (
        None,
        "req/s",
        "unavailable",
        "insufficient_metric_samples",
        0,
        3,
        3,
    )


def test_duplicate_repetition_indexes_are_rejected(tmp_path) -> None:
    database = _point_database(tmp_path, [10, 20, 30])
    with database.connect() as connection:
        policy = {
            "sweep_point_id": "run-point-0001",
            "repetition_index": 1,
        }
        connection.execute(
            "UPDATE trials SET projection_policy_json=? "
            "WHERE trial_id='run-point-0001-rep-002'",
            (json.dumps(policy),),
        )

    with pytest.raises(ValueError, match="repetition indexes"):
        aggregate_repetitions(database, "run", expected_repetitions=3)


def test_sweep_point_bound_covers_catalog_repetition_expansion() -> None:
    from perf_benchmark.results.evidence import MAX_SWEEP_POINT_METRICS
    from perf_benchmark.results.formulas import WINDOW_ORDER
    from perf_benchmark.results.metric_catalog import METRIC_CATALOG

    identities = sum(len(item.statistics) for item in METRIC_CATALOG.values()) * len(
        WINDOW_ORDER
    )
    assert identities * 9 + 4 + 2048 <= MAX_SWEEP_POINT_METRICS
