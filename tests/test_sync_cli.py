from __future__ import annotations

import json
import sqlite3
from argparse import Namespace
from pathlib import Path

from perf_benchmark.plugins.host.catalog import PluginActivation
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase
from result_facts_support import STEADY_POLICY, run_facts, trial_facts
from perf_benchmark.cli.commands.sync import run_sync
from perf_benchmark.cli import main
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.plugins.delivery.mysql_result_sink.sink import write_canonical_projection
from perf_benchmark.results.run_projection import complete_run_projection


def test_sync_cli_reads_canonical_run_ids(tmp_path: Path, monkeypatch, capsys) -> None:
    for name, value in {
        "PERF_MYSQL_HOST": "mysql.example",
        "PERF_MYSQL_PORT": "3306",
        "PERF_MYSQL_USER": "benchmark",
        "PERF_MYSQL_PASSWORD": "secret",
        "PERF_MYSQL_DB": "perf",
    }.items():
        monkeypatch.setenv(name, value)
    database = tmp_path / "canonical.db"
    result_database = ResultDatabase(database)
    ingestion = PersistedFactIngestion(result_database)
    ingestion.begin_run("run-a", effective_config={}, run_facts=run_facts())
    ingestion.begin_run("run-b", effective_config={}, run_facts=run_facts())
    ingestion.begin_trial(
        "run-a-trial",
        "run-a",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    ingestion.begin_trial(
        "run-b-trial",
        "run-b",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    with result_database.connect() as connection:
        connection.execute("UPDATE runs SET status='completed', completed_at=CURRENT_TIMESTAMP")
        connection.execute("UPDATE trials SET status='completed', completed_at=CURRENT_TIMESTAMP")
        connection.execute(
            "INSERT INTO metric_points(trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "run-a-trial",
                "trial",
                "",
                "overall",
                "request_throughput",
                "value",
                1.0,
                "req/s",
                FORMULA_VERSION,
            ),
        )
    complete_run_projection(result_database, "run-a", ("mysql",))
    payloads = []

    class Sink:
        def __init__(self, _config) -> None:
            pass

        def deliver(self, payload, execution) -> None:
            payloads.append(payload)
            assert execution.run_id == "run-a"
            assert execution.plugin_name == "mysql"

    monkeypatch.setattr(
        "perf_benchmark.cli.commands.sync.result_sink_binding",
        lambda name, _config: PluginActivation(
            name=name,
            plugin=name,
            version="1",
            scope="execution",
            config={},
            criticality="required",
            provides=("result-sink",),
            factory=lambda config: Sink(config),
        ),
    )
    assert run_sync(Namespace(db_file=str(database), db_dir=None, limit=1)) == 0
    payload = payloads[0]
    assert payload["run"]["run_id"] == "run-a"
    assert payload["run"]["effective_config"] == {}
    assert payload["run_facts"]["prepared_dataset_identity"] == "dataset-1"
    assert payload["trials"][0]["selection"]["prepared_dataset_identity"] == "dataset-1"
    assert "manifest" not in json.dumps(payload).lower()
    assert '"delivered": 1' in capsys.readouterr().out
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT status FROM result_outbox WHERE run_id='run-a'"
        ).fetchone() == ("delivered",)
    with sqlite3.connect(tmp_path / "result-projections" / "post-process.sqlite3") as connection:
        assert connection.execute(
            "SELECT kind, status FROM post_process_executions"
        ).fetchone() == ("mysql", "succeeded")


def test_mysql_projection_writes_only_dedicated_fact_json() -> None:
    class Cursor:
        def __init__(self) -> None:
            self.calls = []

        def execute(self, statement, parameters=()) -> None:
            self.calls.append((statement, tuple(parameters)))

    cursor = Cursor()
    payload = {
        "run": {
            "run_id": "run-a",
            "status": "completed",
            "effective_config": {"target": {"model": "model-a"}},
        },
        "run_facts": {"prepared_dataset_identity": "dataset-1"},
        "trials": [
            {
                "trial_id": "trial-a",
                "status": "completed",
                "workload_kind": "fixed-concurrency",
                "workload_config": {"concurrency": 2},
                "selection": {"selection_id": "selection-1"},
                "scheduling": [{"execution": "measured", "policy_hash": "policy-1"}],
                "summary": {"request_throughput": 1.0},
                "diagnostics": {"status": "ok"},
            }
        ],
    }

    write_canonical_projection(cursor, payload)

    statements = "\n".join(statement for statement, _ in cursor.calls)
    assert "manifest" not in statements.lower()
    run_parameters = next(
        parameters
        for statement, parameters in cursor.calls
        if "INSERT INTO benchmark_runs" in statement
    )
    trial_parameters = next(
        parameters
        for statement, parameters in cursor.calls
        if "INSERT INTO benchmark_trials" in statement
    )
    assert json.loads(run_parameters[2]) == {"target": {"model": "model-a"}}
    assert json.loads(run_parameters[3]) == {"prepared_dataset_identity": "dataset-1"}
    assert json.loads(trial_parameters[5]) == {"selection_id": "selection-1"}
    assert json.loads(trial_parameters[6]) == [{"execution": "measured", "policy_hash": "policy-1"}]


def test_sync_rejects_non_positive_limit_before_resolving_credentials(tmp_path: Path) -> None:
    database = tmp_path / "results.db"
    database.touch()

    assert main(["sync", "--db-file", str(database), "--limit", "0"]) == 2
