from __future__ import annotations

import sqlite3
from argparse import Namespace
from pathlib import Path

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.results.schema import initialize_schema
from perf_benchmark.cli.commands.sync import run_sync
from perf_benchmark.cli import main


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
    with sqlite3.connect(database) as connection:
        initialize_schema(connection)
        connection.executemany(
            "INSERT INTO runs(run_id,status,effective_config_json,manifest_json) VALUES (?,?,?,?)",
            (
                ("run-a", "completed", "{}", "{}"),
                ("run-b", "completed", "{}", "{}"),
            ),
        )
        connection.execute(
            "INSERT INTO result_outbox(run_id,kind,payload_json) VALUES (?,?,?)",
            ("run-a", "mysql", '{"run":{"run_id":"run-a"}}'),
        )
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
        lambda name, _config: PluginBinding(
            "result-sink", name, "1", factory=lambda config: Sink(config)
        ),
    )
    assert run_sync(Namespace(db_file=str(database), db_dir=None, limit=1)) == 0
    assert payloads[0]["run"]["run_id"] == "run-a"
    assert '"delivered": 1' in capsys.readouterr().out
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT status FROM result_outbox WHERE run_id='run-a'"
        ).fetchone() == ("delivered",)
    with sqlite3.connect(tmp_path / "result-projections" / "post-process.sqlite3") as connection:
        assert connection.execute(
            "SELECT kind, status FROM post_process_executions"
        ).fetchone() == ("mysql", "succeeded")


def test_sync_rejects_non_positive_limit_before_resolving_credentials(tmp_path: Path) -> None:
    database = tmp_path / "results.db"
    database.touch()

    assert main(["sync", "--db-file", str(database), "--limit", "0"]) == 2
