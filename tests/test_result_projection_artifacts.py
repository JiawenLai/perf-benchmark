from __future__ import annotations

import sqlite3
import asyncio
import json

import pytest

from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjectionRef,
    ResultProjector,
)
from perf_benchmark.results.migration import ResultStoreMigrator
from perf_benchmark.results.projection_post_process import ProjectionPostProcessor
from perf_benchmark.results.reports import ReportService
from perf_benchmark.application.result_processor import ResultProcessingIntent, ResultProcessor
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.formulas import FORMULA_VERSION


def _facts(tmp_path, *, trial_status: str = "completed") -> PersistedRunFactsRef:
    database = ResultDatabase(tmp_path / "facts.sqlite3")
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO runs(run_id, status, effective_config_json, manifest_json) "
            "VALUES ('run', ?, '{}', '{}')",
            ("completed" if trial_status == "completed" else "running",),
        )
        connection.execute(
            "INSERT INTO trials(trial_id, run_id, status, workload_kind, "
            "workload_config_json) VALUES ('trial', 'run', ?, 'fixed', '{}')",
            (trial_status,),
        )
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, "
            "statistic, value, unit, formula_version) "
            "VALUES ('trial', 'trial', '', 'measured', 'throughput', 'mean', 3, "
            "'requests/s', 'formula-v1')"
        )
    return PersistedRunFactsRef(database.path, "run")


def _replace_metric_points_with_v4_schema(connection: sqlite3.Connection) -> None:
    connection.execute("ALTER TABLE metric_points RENAME TO metric_points_v5")
    connection.execute("DROP INDEX idx_metric_points_trial_window")
    connection.execute(
        "CREATE TABLE metric_points ("
        "trial_id TEXT NOT NULL, scope TEXT NOT NULL, scope_id TEXT NOT NULL DEFAULT '', "
        "window TEXT NOT NULL, metric TEXT NOT NULL, statistic TEXT NOT NULL, "
        "value REAL NOT NULL, unit TEXT NOT NULL, formula_version TEXT NOT NULL, "
        "PRIMARY KEY (trial_id, scope, scope_id, window, metric, statistic, formula_version))"
    )
    connection.execute(
        "INSERT INTO metric_points SELECT trial_id, scope, scope_id, window, metric, "
        "statistic, value, unit, formula_version FROM metric_points_v5"
    )
    connection.execute("DROP TABLE metric_points_v5")
    connection.execute(
        "CREATE INDEX idx_metric_points_trial_window "
        "ON metric_points(trial_id, window, metric, statistic)"
    )


def test_result_projection_is_atomic_idempotent_and_versioned(tmp_path):
    facts = _facts(tmp_path)
    projector = ResultProjector(tmp_path / "projections")
    first = projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))
    repeated = projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))
    changed = projector.project(facts, ProjectionContract("contract-v2", "formula-v1"))

    assert repeated == first
    assert changed.projection_id != first.projection_id
    assert first.location.is_file() and changed.location.is_file()
    with sqlite3.connect(projector.executions) as connection:
        attempts = connection.execute(
            "SELECT status, projection_id FROM projection_executions ORDER BY started_at"
        ).fetchall()
    assert len(attempts) == 3
    assert all(status == "succeeded" for status, _ in attempts)


def test_projection_identity_keeps_delivery_kind_boundaries_distinct(tmp_path):
    facts = _facts(tmp_path)
    projector = ResultProjector(tmp_path / "projections")
    first = projector.project(
        facts,
        ProjectionContract("contract-v1", "formula-v1", delivery_kinds=("a,b", "c")),
    )
    second = projector.project(
        facts,
        ProjectionContract("contract-v1", "formula-v1", delivery_kinds=("a", "b,c")),
    )

    assert first.projection_id != second.projection_id


def test_result_projection_rejects_a_corrupt_existing_artifact(tmp_path):
    facts = _facts(tmp_path)
    projector = ResultProjector(tmp_path / "projections")
    projection = projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))
    projection.location.write_bytes(b"corrupt")

    with pytest.raises(RuntimeError, match="invalid existing Result Projection"):
        projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))

    with sqlite3.connect(projector.executions) as connection:
        assert connection.execute(
            "SELECT status, diagnostic FROM projection_executions ORDER BY rowid DESC LIMIT 1"
        ).fetchone() == ("failed", "RuntimeError")


def test_result_projection_rejects_tampered_projected_content(tmp_path):
    facts = _facts(tmp_path)
    projector = ResultProjector(tmp_path / "projections")
    projection = projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))
    with sqlite3.connect(projection.location) as connection:
        connection.execute("UPDATE metric_points SET value=999")

    with pytest.raises(RuntimeError, match="content identity"):
        projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))


def test_projection_identity_covers_raw_facts_and_formula_selects_its_rows(tmp_path):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, "
            "statistic, value, unit, formula_version) VALUES "
            "('trial', 'trial', '', 'measured', 'throughput', 'mean', 9, "
            "'requests/s', 'formula-v2')"
        )

    projector = ResultProjector(tmp_path / "projections")
    first = projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))
    second = projector.project(facts, ProjectionContract("contract-v1", "formula-v2"))

    with sqlite3.connect(first.location) as connection:
        assert connection.execute(
            "SELECT value FROM projected_metric_points WHERE metric='throughput'"
        ).fetchall() == [(3.0,)]
    with sqlite3.connect(second.location) as connection:
        assert connection.execute(
            "SELECT value FROM projected_metric_points WHERE metric='throughput'"
        ).fetchall() == [(9.0,)]

    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "UPDATE runs SET manifest_json=? WHERE run_id='run'", ('{"changed":true}',)
        )
        connection.commit()
    changed = projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))
    assert changed.facts_identity != first.facts_identity


def test_current_formula_projection_recomputes_metric_points_from_request_facts(tmp_path):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "UPDATE trials SET measured_start_ns=0, measured_end_ns=1000000000 "
            "WHERE trial_id='trial'"
        )
        connection.execute("DELETE FROM metric_points")
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, "
            "statistic, value, unit, formula_version) VALUES "
            "('trial', 'trial', '', 'overall', 'request_throughput', 'value', 999, "
            "'req/s', ?)",
            (FORMULA_VERSION,),
        )
        connection.execute(
            "INSERT INTO logical_requests(request_id, trial_id, phase, source_request_id, "
            "outcome, terminal_attempt_id, offered_ns, completed_ns, attempt_count) "
            "VALUES ('request', 'trial', 'steady', 'source', 'success', 'attempt', 0, "
            "1000000000, 1)"
        )
        connection.execute(
            "INSERT INTO request_results(attempt_id, request_id, trial_id, source_request_id, "
            "outcome, scheduled_ns, started_ns, first_output_ns, completed_ns, "
            "token_offsets_json, prompt_tokens, completion_tokens, cached_tokens) "
            "VALUES ('attempt', 'request', 'trial', 'source', 'success', 0, 0, 1, "
            "1000000000, '[]', 1, 1, 0)"
        )
        connection.execute(
            "INSERT INTO metric_samples(trial_id, request_id, metric, value, formula_version) "
            "VALUES ('trial', 'request', 'e2e_ms', 1000, ?)",
            (FORMULA_VERSION,),
        )

    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", FORMULA_VERSION)
    )

    with sqlite3.connect(projection.location) as connection:
        assert connection.execute(
            "SELECT value FROM projected_metric_points "
            "WHERE metric='request_throughput' AND statistic='value'"
        ).fetchone() == (1.0,)
        assert connection.execute(
            "SELECT value FROM metric_samples WHERE metric='e2e_ms'"
        ).fetchone() == (1000.0,)


def test_trial_projection_does_not_inherit_run_delivery_outbox(tmp_path):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "INSERT INTO result_outbox(run_id, kind, payload_json) "
            "VALUES ('run', 'mysql', '{\"stale\":true}')"
        )

    projection = ResultProjector(tmp_path / "projections").project(
        facts,
        ProjectionContract("contract-v1", "formula-v1", scope="trial"),
        trial_id="trial",
    )

    with sqlite3.connect(projection.location) as connection:
        assert connection.execute("SELECT COUNT(*) FROM result_outbox").fetchone() == (0,)


def test_projection_rebuilds_remote_payload_from_projected_metrics(tmp_path):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "INSERT INTO result_outbox(run_id, kind, payload_json) "
            "VALUES ('run', 'mysql', '{\"stale\":true}')"
        )

    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", "formula-v1", delivery_kinds=("mysql",))
    )

    with sqlite3.connect(projection.location) as connection:
        payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM result_outbox WHERE kind='mysql'"
            ).fetchone()[0]
        )
    assert "stale" not in payload
    assert payload["trials"][0]["summary"]["throughput"]["mean"] == 3.0


def test_incomplete_facts_require_an_explicit_diagnostic_projection(tmp_path):
    facts = _facts(tmp_path, trial_status="running")
    projector = ResultProjector(tmp_path / "projections")

    with pytest.raises(RuntimeError, match="complete persisted facts"):
        projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))

    diagnostic = projector.project(
        facts,
        ProjectionContract("contract-v1", "formula-v1", diagnostic=True),
    )
    assert diagnostic.location.is_file()


def test_formal_projection_rejects_online_observations(tmp_path):
    projector = ResultProjector(tmp_path / "projections")
    with pytest.raises(TypeError, match="Persisted Run Facts"):
        projector.project(
            {"online_throughput": 3},  # type: ignore[arg-type]
            ProjectionContract("contract-v1", "formula-v1"),
        )


def test_result_store_migration_is_verified_copy_on_write(tmp_path):
    facts = _facts(tmp_path)
    source_bytes = facts.database.read_bytes()
    target = tmp_path / "migrated.sqlite3"

    migrated = ResultStoreMigrator().migrate(facts.database, target)

    assert migrated.target == target.resolve()
    assert facts.database.read_bytes() == source_bytes
    with ResultDatabase(target).connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM metric_points").fetchone()[0] == 1
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='projection_metadata'"
        ).fetchone()


@pytest.mark.parametrize("version", [1, 4])
def test_result_store_migration_accepts_supported_historical_schemas(tmp_path, version):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "UPDATE schema_info SET version=?, schema_id=?",
            (version, f"perf-benchmark-results-v{version}"),
        )
        for column in ("measured_start_ns", "measured_end_ns"):
            connection.execute(f"ALTER TABLE trials DROP COLUMN {column}")
        _replace_metric_points_with_v4_schema(connection)
        if version == 1:
            connection.execute("DROP TABLE arrival_facts")
            connection.execute("ALTER TABLE session_results DROP COLUMN phase")
            for column in (
                "projection_policy_json",
                "projection_contract_version",
                "projection_formula_version",
                "steady_duration_ns",
            ):
                connection.execute(f"ALTER TABLE trials DROP COLUMN {column}")
    source_bytes = facts.database.read_bytes()
    target = tmp_path / f"migrated-v{version}.sqlite3"

    ResultStoreMigrator().migrate(facts.database, target)

    assert facts.database.read_bytes() == source_bytes
    with ResultDatabase(target).connect() as connection:
        assert connection.execute("SELECT version FROM schema_info").fetchone() == (5,)
        assert connection.execute("SELECT COUNT(*) FROM metric_points").fetchone() == (1,)


def test_result_store_migration_rejects_a_mislabeled_historical_schema(tmp_path):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "UPDATE schema_info SET version=1, schema_id='perf-benchmark-results-v1'"
        )
        _replace_metric_points_with_v4_schema(connection)
        connection.execute("DROP TABLE arrival_facts")
        connection.execute("ALTER TABLE session_results DROP COLUMN phase")
        for column in (
            "projection_policy_json",
            "projection_contract_version",
            "projection_formula_version",
            "measured_start_ns",
            "measured_end_ns",
            "steady_duration_ns",
        ):
            connection.execute(f"ALTER TABLE trials DROP COLUMN {column}")
        for column in ("value",):
            connection.execute(f"ALTER TABLE metric_points DROP COLUMN {column}")
    target = tmp_path / "mislabeled.sqlite3"

    with pytest.raises(RuntimeError, match="metric_points"):
        ResultStoreMigrator().migrate(facts.database, target)

    assert not target.exists()


def test_failed_migration_does_not_publish_destination(tmp_path):
    source = tmp_path / "unsupported.sqlite3"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE unexpected(value TEXT)")
    target = tmp_path / "target.sqlite3"

    with pytest.raises(RuntimeError, match="incompatible result database"):
        ResultStoreMigrator().migrate(source, target)

    assert not target.exists()


def test_post_processing_is_projection_specific_and_independently_audited(tmp_path):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, "
            "statistic, value, unit, formula_version) VALUES "
            "('trial', 'trial', '', 'measured', 'throughput', 'mean', 9, "
            "'requests/s', 'formula-v2')"
        )
    projector = ResultProjector(tmp_path / "projections")
    first = projector.project(facts, ProjectionContract("contract-v1", "formula-v1"))
    second = projector.project(facts, ProjectionContract("contract-v1", "formula-v2"))
    processor = ProjectionPostProcessor(tmp_path / "post-process.sqlite3")

    def report(projection):
        path = tmp_path / f"{projection.projection_id}.txt"
        path.write_text(projection.formula_identity, encoding="utf-8")
        return path

    processor.execute(
        first,
        kind="report",
        implementation_identity="text-report-v1",
        config={"format": "text"},
        operation=report,
    )
    processor.execute(
        second,
        kind="report",
        implementation_identity="text-report-v1",
        config={"format": "text"},
        operation=report,
    )
    processor.enqueue_delivery(first, "remote", {"value": 1})
    processor.enqueue_delivery(second, "remote", {"value": 1})

    with sqlite3.connect(processor.database) as connection:
        assert (
            connection.execute(
                "SELECT COUNT(DISTINCT projection_id) FROM post_process_executions"
            ).fetchone()[0]
            == 2
        )
        assert connection.execute("SELECT COUNT(*) FROM delivery_outbox").fetchone()[0] == 2


def test_projection_delivery_failure_is_isolated_and_retry_is_a_new_execution(tmp_path):
    facts = _facts(tmp_path)
    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", "formula-v1")
    )
    processor = ProjectionPostProcessor(tmp_path / "post-process.sqlite3")
    payload = {"run_id": facts.run_id}

    with pytest.raises(OSError, match="remote unavailable"):
        processor.execute_delivery(
            projection,
            kind="remote",
            implementation_identity="remote-v1",
            config={},
            payload=payload,
            operation=lambda _projection: (_ for _ in ()).throw(OSError("remote unavailable")),
        )
    processor.execute_delivery(
        projection,
        kind="remote",
        implementation_identity="remote-v1",
        config={},
        payload=payload,
        operation=lambda _projection: None,
    )

    with sqlite3.connect(facts.database) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone() == ("completed",)
    with sqlite3.connect(processor.database) as connection:
        assert connection.execute(
            "SELECT status FROM post_process_executions ORDER BY rowid"
        ).fetchall() == [("failed",), ("succeeded",)]
        assert connection.execute("SELECT status FROM delivery_outbox").fetchone() == ("delivered",)


def test_post_processing_rejects_a_projection_reference_identity_mismatch(tmp_path):
    facts = _facts(tmp_path)
    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", "formula-v1")
    )
    processor = ProjectionPostProcessor(tmp_path / "post-process.sqlite3")
    forged = ResultProjectionRef(
        projection.location,
        "wrong-projection-id",
        projection.facts_identity,
        projection.contract_version,
        projection.formula_identity,
        projection.scope_id,
    )

    with pytest.raises(ValueError, match="identity"):
        processor.execute(
            forged,
            kind="report",
            implementation_identity="text-report-v1",
            config={},
            operation=lambda _projection: None,
        )

    with sqlite3.connect(processor.database) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM post_process_executions"
        ).fetchone() == (0,)


def test_projection_drops_payload_and_credential_fields_from_persisted_facts(tmp_path):
    facts = _facts(tmp_path)
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "UPDATE runs SET effective_config_json=?, manifest_json=? WHERE run_id='run'",
            (
                json.dumps(
                    {
                        "target": {
                            "extra_headers": {"X-Tenant": "header-secret"},
                            "extra_body": {"prompt": "private prompt"},
                        },
                        "credentials": {"password": "credential-secret"},
                    }
                ),
                json.dumps({"response_body": "private response"}),
            ),
        )

    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", "formula-v1")
    )

    assert b"header-secret" not in projection.location.read_bytes()
    assert b"private prompt" not in projection.location.read_bytes()
    assert b"credential-secret" not in projection.location.read_bytes()
    assert b"private response" not in projection.location.read_bytes()


def test_post_processing_rejects_tampered_projection_content(tmp_path):
    facts = _facts(tmp_path)
    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", "formula-v1")
    )
    with sqlite3.connect(projection.location) as connection:
        connection.execute("UPDATE metric_points SET value=999")
    processor = ProjectionPostProcessor(tmp_path / "post-process.sqlite3")

    with pytest.raises(ValueError, match="content identity"):
        processor.execute(
            projection,
            kind="export",
            implementation_identity="csv-export-v1",
            config={},
            operation=lambda _projection: None,
        )

    with sqlite3.connect(processor.database) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM post_process_executions"
        ).fetchone() == (0,)


def test_post_processing_rejects_tampered_projection_metadata(tmp_path):
    facts = _facts(tmp_path)
    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", "formula-v1")
    )
    with sqlite3.connect(projection.location) as connection:
        connection.execute("UPDATE projection_metadata SET complete=0")
    processor = ProjectionPostProcessor(tmp_path / "post-process.sqlite3")

    with pytest.raises(ValueError, match="Result Projection"):
        processor.execute(
            projection,
            kind="report",
            implementation_identity="text-report-v1",
            config={},
            operation=lambda _projection: None,
        )


def test_delivery_does_not_enqueue_before_projection_identity_validation(tmp_path):
    facts = _facts(tmp_path)
    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v1", "formula-v1")
    )
    forged = ResultProjectionRef(
        projection.location,
        "wrong-projection-id",
        projection.facts_identity,
        projection.contract_version,
        projection.formula_identity,
        projection.scope_id,
    )
    processor = ProjectionPostProcessor(tmp_path / "post-process.sqlite3")

    with pytest.raises(ValueError, match="identity"):
        processor.execute_delivery(
            forged,
            kind="remote",
            implementation_identity="remote-v1",
            config={},
            payload={"run_id": facts.run_id},
            operation=lambda _projection: None,
        )

    with sqlite3.connect(processor.database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM delivery_outbox").fetchone() == (0,)


def test_reprojection_report_and_export_need_only_persisted_run_facts(tmp_path):
    facts = _facts(tmp_path)
    prepared_dataset = tmp_path / "prepared-dataset.parquet"
    prepared_workload = tmp_path / "prepared-workload.parquet"
    prepared_dataset.write_bytes(b"dataset payload")
    prepared_workload.write_bytes(b"workload payload")
    with sqlite3.connect(facts.database) as connection:
        connection.execute(
            "UPDATE runs SET manifest_json=? WHERE run_id='run'",
            (
                json.dumps(
                    {
                        "prepared_dataset": str(prepared_dataset),
                        "prepared_workload": str(prepared_workload),
                    }
                ),
            ),
        )
    prepared_dataset.unlink()
    prepared_workload.unlink()

    projection = ResultProjector(tmp_path / "projections").project(
        facts, ProjectionContract("contract-v2", "formula-v1")
    )
    processor = ProjectionPostProcessor(tmp_path / "post-process.sqlite3")

    def load_report(item):
        ReportService(item.location).load_trial("trial")

    report = processor.execute(
        projection,
        kind="report",
        implementation_identity="report-v1",
        config={},
        operation=load_report,
    )
    output = tmp_path / "report.html"
    export = processor.execute(
        projection,
        kind="export",
        implementation_identity="html-v1",
        config={"output": str(output)},
        operation=lambda item: ReportService(item.location).export("trial", "html", output),
    )

    assert report.projection_id == projection.projection_id
    assert export.projection_id == projection.projection_id
    assert output.is_file()
    with sqlite3.connect(processor.database) as connection:
        assert connection.execute(
            "SELECT kind, status FROM post_process_executions ORDER BY rowid"
        ).fetchall() == [("report", "succeeded"), ("export", "succeeded")]


def test_async_result_processor_needs_only_persisted_facts(tmp_path):
    facts = _facts(tmp_path)
    processor = ResultProcessor(ResultProjector(tmp_path / "projections"))
    projection = asyncio.run(
        processor.process(
            ResultProcessingIntent(
                facts,
                ProjectionContract("contract-v1", "formula-v1"),
            )
        )
    )

    assert projection.location.is_file()


def test_trial_observation_evaluates_typed_slo_and_stop_from_projection(tmp_path):
    location = tmp_path / "trial-projection.sqlite3"
    policy = {
        "slo": [
            {
                "metric": "ttft",
                "statistic": "p95",
                "operator": "<=",
                "threshold": 100,
            }
        ],
        "stop": [
            {
                "metric": "decode_throughput",
                "statistic": "am",
                "operator": ">=",
                "threshold": 20,
            }
        ],
    }
    with sqlite3.connect(location) as connection:
        connection.execute(
            "CREATE TABLE trials(trial_id TEXT PRIMARY KEY, projection_policy_json TEXT)"
        )
        connection.execute(
            "CREATE TABLE projected_metric_points("
            "trial_id TEXT, scope TEXT, scope_id TEXT, window TEXT, "
            "metric TEXT, statistic TEXT, value REAL, availability TEXT)"
        )
        connection.execute(
            "INSERT INTO trials VALUES ('trial', ?)",
            (json.dumps(policy),),
        )
        connection.executemany(
            "INSERT INTO projected_metric_points VALUES ('trial', 'trial', '', 'overall', ?, ?, ?, 'available')",
            (
                ("ttft", "p95", 90),
                ("decode_throughput", "am", 25),
                ("e2e", "p50", 30),
                ("client_healthy", "value", 1),
                ("slo_passed", "value", 1),
                ("slo_qualified", "value", 1),
                ("stop_passed", "value", 1),
                ("stop_qualified", "value", 1),
                ("trial_qualified", "value", 1),
                ("hard_failure", "value", 0),
            ),
        )
    processor = ResultProcessor(ResultProjector(tmp_path / "unused-projections"))
    projection = ResultProjectionRef(
        location,
        "projection",
        "facts",
        "contract",
        "formula",
        "trial",
    )

    observation = asyncio.run(processor.trial_observation(projection))

    assert observation.slo_passed is True
    assert observation.stop_passed is True
    assert observation.values["ttft.p95"] == 90
    assert observation.values["decode_throughput.am"] == 25
    assert observation.values["e2el.median"] == 30
    assert "e2e.p50" not in observation.values


def test_trial_observation_uses_projection_authoritative_decisions(tmp_path):
    location = tmp_path / "authoritative-trial.sqlite3"
    policy = {
        "slo": [{"metric": "ttft", "statistic": "p95", "operator": "<=", "threshold": 100}],
        "stop": [{"metric": "decode_throughput", "statistic": "am", "operator": ">=", "threshold": 20}],
    }
    with sqlite3.connect(location) as connection:
        connection.execute("CREATE TABLE trials(trial_id TEXT PRIMARY KEY, projection_policy_json TEXT)")
        connection.execute(
            "CREATE TABLE projected_metric_points("
            "trial_id TEXT, scope TEXT, scope_id TEXT, window TEXT, metric TEXT, statistic TEXT, "
            "value REAL, availability TEXT)"
        )
        connection.execute("INSERT INTO trials VALUES ('trial', ?)", (json.dumps(policy),))
        connection.executemany(
            "INSERT INTO projected_metric_points VALUES ('trial', 'trial', '', 'overall', ?, ?, ?, 'available')",
            (
                ("ttft", "p95", 90),
                ("decode_throughput", "mean", 25),
                ("slo_passed", "value", 0),
                ("slo_qualified", "value", 1),
                ("stop_passed", "value", 1),
                ("stop_qualified", "value", 1),
                ("trial_qualified", "value", 0),
                ("hard_failure", "value", 1),
                ("hard_failure_max_duration", "value", 1),
            ),
        )
    processor = ResultProcessor(ResultProjector(tmp_path / "unused-projections"))
    projection = ResultProjectionRef(location, "projection", "facts", "contract", "formula", "trial")

    observation = asyncio.run(processor.trial_observation(projection))

    assert observation.slo_passed is False
    assert observation.stop_passed is True
    assert observation.qualified is False
    assert observation.hard_failure == "max_duration"


def test_missing_stop_metric_is_not_a_hard_failure(tmp_path):
    location = tmp_path / "missing-stop.sqlite3"
    policy = {
        "slo": [{"metric": "ttft", "statistic": "p95", "operator": "<=", "threshold": 100}],
        "stop": [{"metric": "decode_throughput", "statistic": "am", "operator": ">=", "threshold": 20}],
    }
    with sqlite3.connect(location) as connection:
        connection.execute("CREATE TABLE trials(trial_id TEXT PRIMARY KEY, projection_policy_json TEXT)")
        connection.execute(
            "CREATE TABLE projected_metric_points(trial_id TEXT, scope TEXT, scope_id TEXT, window TEXT, "
            "metric TEXT, statistic TEXT, value REAL, availability TEXT)"
        )
        connection.execute("INSERT INTO trials VALUES ('trial', ?)", (json.dumps(policy),))
        connection.executemany(
            "INSERT INTO projected_metric_points VALUES ('trial', 'trial', '', 'overall', ?, ?, ?, 'available')",
            (("slo_passed", "value", 1), ("stop_passed", "value", 0), ("trial_qualified", "value", 1)),
        )
    projection = ResultProjectionRef(location, "projection", "facts", "contract", "formula", "trial")
    observation = asyncio.run(
        ResultProcessor(ResultProjector(tmp_path / "unused-projections")).trial_observation(projection)
    )

    assert observation.stop_passed is False
    assert observation.qualified is True
    assert observation.hard_failure is None
