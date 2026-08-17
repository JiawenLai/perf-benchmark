from __future__ import annotations

from result_facts_support import STEADY_POLICY, run_facts, trial_facts

import sqlite3
from pathlib import Path

import pytest

from perf_benchmark.results.export_execution import execute_export
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.reports import exporter_bindings
from perf_benchmark.results.schema import ResultDatabase


def _facts(path: Path) -> Path:
    database = ResultDatabase(path)
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run("run", effective_config={}, run_facts=run_facts())
    ingestion.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    with database.connect() as connection:
        connection.execute("UPDATE runs SET status='completed', completed_at=CURRENT_TIMESTAMP")
        connection.execute("UPDATE trials SET status='completed', completed_at=CURRENT_TIMESTAMP")
        connection.execute(
            "INSERT INTO metric_points(trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version) "
            "VALUES ('trial','trial','','overall','request_throughput','value',1,'req/s',?)",
            (FORMULA_VERSION,),
        )
    return path


def test_export_is_rebuilt_from_facts_and_uses_independent_post_process(tmp_path: Path) -> None:
    database = _facts(tmp_path / "facts.sqlite3")
    output = tmp_path / "report.html"
    binding = exporter_bindings(("html",), comparison=False)[0]

    execute_export(database, binding, output, run_ids=("run",))

    assert output.is_file()
    post_process = tmp_path / "result-projections" / "post-process.sqlite3"
    with sqlite3.connect(post_process) as connection:
        assert connection.execute(
            "SELECT projection_id, kind, status FROM post_process_executions"
        ).fetchone()[1:] == ("report", "succeeded")


def test_failed_lifecycle_facts_redact_exception_text(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "facts.sqlite3")
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run("run", effective_config={}, run_facts=run_facts())
    ingestion.interrupt_run("run", RuntimeError("prompt=private authorization=secret"))

    with sqlite3.connect(database.path) as connection:
        error = connection.execute("SELECT error FROM runs WHERE run_id='run'").fetchone()[0]
    assert "private" not in error and "secret" not in error
    assert "RuntimeError" in error


def test_retry_must_use_a_new_run_identity(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "facts.sqlite3")
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run("run-1", effective_config={}, run_facts=run_facts())
    with pytest.raises(ValueError, match="already exists"):
        ingestion.begin_run("run-1", effective_config={}, run_facts=run_facts())
    ingestion.begin_run("run-2", effective_config={}, run_facts=run_facts())
