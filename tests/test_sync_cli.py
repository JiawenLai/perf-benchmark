from __future__ import annotations

import sqlite3
from argparse import Namespace
from pathlib import Path

from perf_benchmark.sync_cli import run_sync


def test_sync_cli_imports_legacy_sqlite_and_delivers_projection(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE summary_data(case_id TEXT, model TEXT, batch INTEGER, mean_TTFT REAL)"
        )
        connection.execute("INSERT INTO summary_data VALUES ('case-a','model-a',4,100)")
    payloads = []

    class Sink:
        def __init__(self, _config) -> None:
            pass

        def deliver(self, payload) -> None:
            payloads.append(payload)

    monkeypatch.setattr("perf_benchmark.sync_cli.MySqlResultSink", Sink)

    assert run_sync(Namespace(db_file=str(database), db_dir=None, limit=100)) == 0
    assert payloads[0]["run"]["run_id"] == "case-a"
    assert '"delivered": 1' in capsys.readouterr().out
