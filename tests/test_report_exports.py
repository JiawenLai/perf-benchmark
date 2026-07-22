from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from perf_benchmark.cli import main
from perf_benchmark.results.reports import ReportQueryService
from perf_benchmark.results.schema import initialize_schema


def _database(path: Path) -> Path:
    with sqlite3.connect(path) as connection:
        initialize_schema(connection)
        connection.execute(
            "INSERT INTO runs(run_id,status,effective_config_json,manifest_json) VALUES (?,?,?,?)",
            ("run-a", "completed", json.dumps({"target": {"model": "model-a"}}), "{}"),
        )
        connection.execute(
            "INSERT INTO trials(trial_id,run_id,status,workload_kind,workload_config_json) "
            "VALUES (?,?,?,?,?)",
            (
                "run-a-trial-0001",
                "run-a",
                "completed",
                "fixed-concurrency",
                json.dumps({"concurrency": 2}),
            ),
        )
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES ('run-a-trial-0001','trial','','overall',?,?,?,?, '1')",
            (
                ("request_throughput", "value", 4.0, "req/s"),
                ("ttft", "mean", 100.0, "ms"),
                ("ttft", "p95", 150.0, "ms"),
                ("capacity", "passed", 1.0, "boolean"),
            ),
        )
    return path


def test_run_id_exports_completed_run_to_html(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    output = tmp_path / "report.html"
    assert main(
        [
            "export",
            "--db",
            str(database),
            "--run-id",
            "run-a",
            "--format",
            "html",
            "--output",
            str(output),
        ]
    ) == 0
    rendered = output.read_text(encoding="utf-8")
    assert "run-a" in rendered and "run-a-trial-0001" in rendered


def test_report_query_uses_run_id_and_bounded_request_queries(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    service = ReportQueryService(database, fetch_batch_size=1)
    report = service.load_trial("run-a-trial-0001")
    assert report.run_id == "run-a"
    assert service.run_ids() == {"run-a"}


def test_report_query_builds_summary_from_metric_points_without_summary_json(tmp_path: Path) -> None:
    database = tmp_path / "metric-points.db"
    with sqlite3.connect(database) as connection:
        initialize_schema(connection)
        connection.execute(
            "INSERT INTO runs(run_id,status,effective_config_json,manifest_json) VALUES (?,?,?,?)",
            ("run-a", "completed", "{}", "{}"),
        )
        connection.execute(
            "INSERT INTO trials(trial_id,run_id,status,workload_kind,workload_config_json) "
            "VALUES (?,?,?,?,?)",
            ("trial-a", "run-a", "completed", "fixed-concurrency", "{}"),
        )
        connection.execute(
            "INSERT INTO metric_points(trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ("trial-a", "trial", "", "overall", "request_throughput", "value", 3.5, "req/s", "1"),
        )
    report = ReportQueryService(database).load_trial("trial-a")
    assert report.summary["request_throughput"] == 3.5


def test_multi_run_comparison_aligns_canonical_run_ids(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO runs(run_id,status,effective_config_json,manifest_json) VALUES (?,?,?,?)",
            ("run-b", "completed", json.dumps({"target": {"model": "model-b"}}), "{}"),
        )
        connection.execute(
            "INSERT INTO trials(trial_id,run_id,status,workload_kind,workload_config_json) "
            "VALUES (?,?,?,?,?)",
            (
                "run-b-trial-0001",
                "run-b",
                "completed",
                "fixed-concurrency",
                json.dumps({"concurrency": 2}),
            ),
        )
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES (?,?,?,?,?,?,?,?,?)",
            ("run-b-trial-0001", "trial", "", "overall", "request_throughput", "value", 5.0, "req/s", "1"),
        )
    report = ReportQueryService(database).build_comparison(("run-a", "run-b"))
    assert report.run_ids == ("run-a", "run-b")
    assert report.rows[0].cells[0].trial_id == "run-a-trial-0001"
