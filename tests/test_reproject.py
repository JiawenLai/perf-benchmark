from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from perf_benchmark.cli.runtime import main
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase


def _completed_v1_trial(path: Path) -> ResultDatabase:
    database = ResultDatabase(path)
    facts = PersistedFactIngestion(database)
    facts.begin_run("run", effective_config={}, manifest={})
    facts.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO logical_requests(request_id, trial_id, phase, source_request_id, "
            "outcome, terminal_attempt_id, offered_ns, completed_ns, attempt_count) "
            "VALUES ('request', 'trial', 'steady', 'source', 'success', 'attempt', 0, 500000000, 1)"
        )
        connection.execute(
            "INSERT INTO request_results(attempt_id, request_id, trial_id, phase, "
            "source_request_id, outcome, scheduled_ns, started_ns, first_output_ns, "
            "completed_ns, token_offsets_json, itl_ns_json, prompt_tokens, completion_tokens, "
            "cached_tokens) VALUES ('attempt', 'request', 'trial', 'steady', 'source', "
            "'success', 0, 100000000, 200000000, 500000000, '[]', '[100000000]', 10, 5, 2)"
        )
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, statistic, "
            "value, unit, formula_version) VALUES "
            "('trial', 'trial', '', 'overall', 'sentinel', 'value', 7, 'count', '1')"
        )
        connection.execute(
            "INSERT INTO metric_samples(trial_id, request_id, metric, value, formula_version) "
            "VALUES ('trial', 'old-sample', 'ttft_ms', 999, '1')"
        )
        connection.execute(
            "UPDATE trials SET status='completed', measured_start_ns=0, "
            "measured_end_ns=1000000000, steady_duration_ns=1000000000, "
            "diagnostics_json=?, projection_formula_version='1', "
            "completed_at='2026-01-01 00:00:00' WHERE trial_id='trial'",
            ('{"kept":true}',),
        )
        connection.execute(
            "UPDATE runs SET status='completed', completed_at='2026-01-01 00:00:00' "
            "WHERE run_id='run'"
        )
    return database


def _fact_rows(path: Path) -> tuple[tuple[object, ...], ...]:
    with sqlite3.connect(path) as connection:
        return tuple(
            row
            for table in ("logical_requests", "request_results", "arrival_facts", "session_results")
            for row in connection.execute(f"SELECT {table!r}, * FROM {table} ORDER BY rowid")
        )


def test_reproject_dry_run_is_read_only_and_execution_preserves_old_formula_points(
    tmp_path: Path, capsys
) -> None:
    database = _completed_v1_trial(tmp_path / "results.db")
    before_facts = _fact_rows(database.path)
    with database.connect() as connection:
        before_trial = connection.execute("SELECT * FROM trials").fetchall()
        before_points = connection.execute("SELECT * FROM metric_points").fetchall()

    assert main(["reproject", "--db", str(database.path), "--run-id", "run", "--dry-run"]) == 0
    dry_run = json.loads(capsys.readouterr().out)
    assert dry_run["trials"] == [
        {
            "trial_id": "trial",
            "from_formula_version": "1",
            "to_formula_version": FORMULA_VERSION,
            "duration_ns": 1_000_000_000,
        }
    ]
    with database.connect() as connection:
        assert connection.execute("SELECT * FROM trials").fetchall() == before_trial
        assert connection.execute("SELECT * FROM metric_points").fetchall() == before_points

    assert main(["reproject", "--db", str(database.path), "--run-id", "run"]) == 0
    capsys.readouterr()
    with database.connect() as connection:
        old_point = connection.execute(
            "SELECT value FROM metric_points WHERE metric='sentinel' AND formula_version='1'"
        ).fetchone()
        new_ttft = connection.execute(
            "SELECT value FROM metric_points WHERE metric='ttft' AND statistic='mean' "
            "AND formula_version=?",
            (FORMULA_VERSION,),
        ).fetchone()
        trial = connection.execute(
            "SELECT projection_formula_version, diagnostics_json, completed_at FROM trials"
        ).fetchone()
        old_samples = connection.execute(
            "SELECT COUNT(*) FROM metric_samples WHERE formula_version='1'"
        ).fetchone()[0]

    assert old_point == (7.0,)
    assert new_ttft == (100.0,)
    assert trial == (FORMULA_VERSION, '{"kept":true}', "2026-01-01 00:00:00")
    assert old_samples == 1
    assert _fact_rows(database.path) == before_facts


def test_reproject_rejects_unknown_run_and_trial_without_completed_duration(
    tmp_path: Path, capsys
) -> None:
    database = ResultDatabase(tmp_path / "results.db")
    facts = PersistedFactIngestion(database)
    facts.begin_run("run", effective_config={}, manifest={})
    facts.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})

    assert main(["reproject", "--db", str(database.path), "--run-id", "missing"]) == 2
    assert "unknown run: missing" in capsys.readouterr().err
    assert main(["reproject", "--db", str(database.path), "--run-id", "run"]) == 2
    assert "trial is not reprojectable: trial" in capsys.readouterr().err
