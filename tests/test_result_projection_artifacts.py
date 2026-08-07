from __future__ import annotations

import sqlite3
import asyncio

import pytest

from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjector,
)
from perf_benchmark.results.migration import ResultStoreMigrator
from perf_benchmark.results.projection_post_process import ProjectionPostProcessor
from perf_benchmark.application.result_processor import ResultProcessingIntent, ResultProcessor
from perf_benchmark.results.schema import ResultDatabase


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
        for column in (
            "measured_start_ns",
            "measured_end_ns",
            "availability",
            "unavailable_reason",
            "valid_sample_count",
            "expected_sample_count",
            "missing_sample_count",
        ):
            table = "trials" if column.startswith("measured_") else "metric_points"
            connection.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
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
        assert connection.execute(
            "SELECT COUNT(DISTINCT projection_id) FROM post_process_executions"
        ).fetchone()[0] == 2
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
        assert connection.execute("SELECT status FROM delivery_outbox").fetchone() == (
            "delivered",
        )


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
