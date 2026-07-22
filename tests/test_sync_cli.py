from __future__ import annotations

import sqlite3
from argparse import Namespace
from pathlib import Path

from perf_benchmark.results.schema import initialize_schema
from perf_benchmark.cli.commands.sync import run_sync


def test_sync_cli_reads_canonical_run_ids(tmp_path: Path, monkeypatch, capsys) -> None:
    database = tmp_path / "canonical.db"
    with sqlite3.connect(database) as connection:
        initialize_schema(connection)
        connection.execute(
            "INSERT INTO runs(run_id,status,effective_config_json,manifest_json) VALUES (?,?,?,?)",
            ("run-a", "completed", "{}", "{}"),
        )
    payloads = []

    class Sink:
        def __init__(self, _config) -> None:
            pass

        def deliver(self, payload) -> None:
            payloads.append(payload)

    monkeypatch.setattr("perf_benchmark.cli.commands.sync.MySqlResultSink", Sink)
    assert run_sync(Namespace(db_file=str(database), db_dir=None, limit=100)) == 0
    assert payloads[0]["run"]["run_id"] == "run-a"
    assert '"delivered": 1' in capsys.readouterr().out
