from __future__ import annotations

import asyncio
import sqlite3

import pytest

from perf_benchmark.core import models as core_models
from perf_benchmark.datasets.preparation.executions import PreparationExecutionStore
from perf_benchmark.results.facts import (
    RunArtifactFacts,
    RunArtifactKind,
    RunFacts,
    SchedulingFacts,
    SchedulingExecution,
    TrialAllocationFacts,
    TrialFacts,
)
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.run_projection import complete_run_facts
from perf_benchmark.results.schema import ResultDatabase


def _run_facts() -> RunFacts:
    return RunFacts(
        preparation_execution_id="preparation-1",
        prepared_dataset_identity="dataset-1",
        route_facts={"kind": "source", "output_kind": "chat"},
        component_graph_hash="component-graph-1",
        diagnostics={"status": "passed"},
        artifacts=(
            RunArtifactFacts(RunArtifactKind.PREPARED_DATASET, "dataset-1"),
            RunArtifactFacts(RunArtifactKind.SELECTION, "selection-artifact-1", "ids-1"),
            RunArtifactFacts(RunArtifactKind.PREPARED_WORKLOAD, "workload-1", "ids-1"),
        ),
    )


def _trial_facts(allocation_hash: str = "allocation-1") -> TrialFacts:
    return TrialFacts(
        selection_id="selection-1",
        prepared_dataset_identity="dataset-1",
        selection_artifact_identity="selection-artifact-1",
        prepared_workload_identity="workload-1",
        selected_ids_hash="ids-1",
        selection_policy_identity="selection-policy-v1",
        selection_diagnostics=(),
        input_condition="none",
        output_tokens=None,
        eligible_count=8,
        required_units=8,
        allocation=TrialAllocationFacts(
            allocation_hash=allocation_hash,
            warmup_rank_start=0,
            warmup_rank_count=2,
            warmup_ids_hash="warmup-ids",
            measured_rank_start=2,
            measured_rank_count=6,
            measured_ids_hash="measured-ids",
        ),
    )


def test_run_facts_reject_duplicate_artifact_identity() -> None:
    artifact = RunArtifactFacts(RunArtifactKind.SELECTION, "selection-1", "ids-1")
    with pytest.raises(ValueError, match="identities must be unique"):
        RunFacts(
            preparation_execution_id="preparation-1",
            prepared_dataset_identity="dataset-1",
            route_facts={},
            component_graph_hash="component-graph-1",
            diagnostics={},
            artifacts=(
                RunArtifactFacts(RunArtifactKind.PREPARED_DATASET, "dataset-1"),
                artifact,
                artifact,
            ),
        )


def test_schema_uses_dedicated_run_trial_and_scheduling_facts(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "facts.db")
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run("run", effective_config={"seed": 7}, run_facts=_run_facts())
    ingestion.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"concurrency": 2},
        trial_facts=_trial_facts(),
    )
    ingestion.record_trial_scheduling(
        "trial",
        scheduling_facts=SchedulingFacts(
            SchedulingExecution.MEASURED,
            "2",
            {"scheduling_contract_version": "2", "scheduling_policy_hash": "policy-1", "bindings": []},
            "policy-1",
        ),
    )

    with database.connect() as connection:
        run_columns = {row[1] for row in connection.execute("PRAGMA table_info(runs)")}
        trial = connection.execute(
            "SELECT prepared_dataset_identity, selection_artifact_identity, "
            "prepared_workload_identity, selected_ids_hash, selection_policy_identity, "
            "allocation_hash, warmup_rank_start, warmup_rank_count, measured_rank_start, "
            "measured_rank_count FROM trials"
        ).fetchone()
        scheduling = connection.execute(
            "SELECT execution, contract_version, policy_hash FROM scheduling_facts"
        ).fetchone()

    assert "manifest_json" not in run_columns
    assert trial == (
        "dataset-1",
        "selection-artifact-1",
        "workload-1",
        "ids-1",
        "selection-policy-v1",
        "allocation-1",
        0,
        2,
        2,
        6,
    )
    assert scheduling == ("measured", "2", "policy-1")
    assert not hasattr(core_models, "DatasetManifest")


def test_complete_interrupted_and_adaptive_runs_keep_independent_facts(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "facts.db")
    complete = PersistedFactIngestion(database)
    complete.begin_run("complete", effective_config={}, run_facts=_run_facts())
    for ordinal in (1, 2):
        trial_id = f"adaptive-{ordinal}"
        complete.begin_trial(
            trial_id,
            "complete",
            workload_kind="fixed-concurrency",
            config={"concurrency": ordinal},
            trial_facts=_trial_facts(f"allocation-{ordinal}"),
        )
        complete.complete_trial(trial_id, diagnostics={"point": ordinal})
    complete_run_facts(database, "complete")

    interrupted = PersistedFactIngestion(database)
    interrupted.begin_run("interrupted", effective_config={}, run_facts=_run_facts())
    interrupted.interrupt_run("interrupted", RuntimeError("target stopped"))

    with database.connect() as connection:
        assert connection.execute(
            "SELECT run_id, status FROM runs ORDER BY run_id"
        ).fetchall() == [("complete", "completed"), ("interrupted", "interrupted")]
        assert connection.execute(
            "SELECT allocation_hash, diagnostics_json FROM trials ORDER BY trial_id"
        ).fetchall() == [
            ("allocation-1", '{"point":1}'),
            ("allocation-2", '{"point":2}'),
        ]


def test_preparation_cleanup_and_post_process_failures_do_not_change_run_status(tmp_path) -> None:
    preparation = PreparationExecutionStore(tmp_path / "preparation-executions")
    running = preparation.begin()
    primary = preparation.fail(running.execution_id, asyncio.CancelledError())
    preparation.record_cleanup_failure(
        running.execution_id,
        RuntimeError("cleanup credential=secret"),
        primary_error=primary,
    )

    database = ResultDatabase(tmp_path / "facts.db")
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run("run", effective_config={}, run_facts=_run_facts())
    ingestion.interrupt_run("run", RuntimeError("execution stopped"))
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO post_process_executions(execution_id, run_id, kind, plugin_name, "
            "plugin_version, config_json, status, error) VALUES "
            "('post-1', 'run', 'report', 'html', '1', '{}', 'failed', 'render failed')"
        )
        assert connection.execute("SELECT status FROM runs").fetchone() == ("interrupted",)
        assert connection.execute(
            "SELECT status, error FROM post_process_executions"
        ).fetchone() == ("failed", "render failed")

    failed_preparation = preparation.get(running.execution_id)
    assert failed_preparation.status.value == "cancelled"
    assert failed_preparation.cleanup_errors == (
        {"error_type": "RuntimeError", "summary": "RuntimeError (details redacted)"},
    )


def test_old_result_schema_is_rejected_without_migration(tmp_path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE runs(run_id TEXT PRIMARY KEY, manifest_json TEXT NOT NULL)"
        )

    with pytest.raises(RuntimeError, match="historical schema upgrades are unsupported"):
        ResultDatabase(path)
