from __future__ import annotations

import csv
import json
import sqlite3
from collections.abc import Iterable
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from rich.console import Console

from result_facts_support import STEADY_POLICY, run_facts, trial_facts
from perf_benchmark.cli import main
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.reports import (
    ReportQueryService,
    exporter_bindings,
)
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.plugins.delivery.console_reporter.render import _print_persisted_facts
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.export_execution import _copy_table


def _post_process_database(database: Path) -> Path:
    return database.parent / "result-projections" / "post-process.sqlite3"


def _database(path: Path) -> Path:
    _insert_run(path, "run-a", model="model-a", workload_config={"concurrency": 2})
    with sqlite3.connect(path) as connection:
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES ('run-a-trial-0001','trial','','overall',?,?,?,?, ?)",
            (
                ("request_throughput", "value", 4.0, "req/s", FORMULA_VERSION),
                ("ttft", "mean", 100.0, "ms", FORMULA_VERSION),
                ("ttft", "p95", 150.0, "ms", FORMULA_VERSION),
                ("capacity", "passed", 1.0, "boolean", FORMULA_VERSION),
            ),
        )
    return path


def _insert_run(
    path: Path,
    run_id: str,
    *,
    model: str | None = None,
    trial_id: str | None = None,
    workload_kind: str = "fixed-concurrency",
    workload_config: dict[str, object] | None = None,
    status: str = "completed",
) -> None:
    database = ResultDatabase(path)
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run(
        run_id,
        effective_config={
            "target": {"model": model} if model is not None else {},
            "dataset": {"format": "jsonl"},
        },
        run_facts=run_facts(route={"platform": "test", "tool_version": "ticket-20"}),
    )
    if trial_id is None:
        trial_id = f"{run_id}-trial-0001"
    ingestion.begin_trial(
        trial_id,
        run_id,
        workload_kind=workload_kind,
        config=workload_config or {},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id=f"{run_id}-selection"),
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE runs SET status=?, completed_at=CURRENT_TIMESTAMP WHERE run_id=?",
            (status, run_id),
        )
        connection.execute(
            "UPDATE trials SET status=?, completed_at=CURRENT_TIMESTAMP WHERE trial_id=?",
            (status if status != "interrupted" else "running", trial_id),
        )


def test_projection_copy_reads_request_facts_in_bounded_batches() -> None:
    rows = [(index,) for index in range(10_000)]

    class Cursor:
        def __init__(self) -> None:
            self.offset = 0
            self.batch_sizes: list[int] = []

        def fetchall(self):
            raise AssertionError("projection copy must not fetch all request facts")

        def fetchmany(self, size: int):
            self.batch_sizes.append(size)
            batch = rows[self.offset : self.offset + size]
            self.offset += len(batch)
            return batch

    cursor = Cursor()

    class Source:
        @staticmethod
        def execute(statement: str):
            if statement.startswith("PRAGMA"):
                return ((0, "value"),)
            assert statement == "SELECT * FROM request_results"
            return cursor

    copied: list[tuple[int]] = []

    class Output:
        @staticmethod
        def executemany(_statement: str, values) -> None:
            copied.extend(values)

    _copy_table(Source(), Output(), "request_results")

    assert copied == rows
    assert len(cursor.batch_sizes) > 1
    assert len(set(cursor.batch_sizes)) == 1


def test_run_id_exports_completed_run_to_html(tmp_path: Path, capsys) -> None:
    database = _database(tmp_path / "results.db")
    output = tmp_path / "report.html"
    assert (
        main(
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
        )
        == 0
    )
    rendered = output.read_text(encoding="utf-8")
    assert "run-a" in rendered and "run-a-trial-0001" in rendered
    assert "manifest" not in rendered.lower()
    service = ReportQueryService(database)
    detail = service.export("run-a-trial-0001", "html", tmp_path / "trial.html")
    trial_html = detail.read_text(encoding="utf-8")
    assert "Run facts" in trial_html and "Trial facts" in trial_html
    assert "Prepared Dataset" in trial_html and "dataset-1" in trial_html
    assert "run-a-selection" in trial_html
    assert "run-a-selection-workload" in trial_html
    assert "allocation-1" in trial_html
    assert "manifest" not in trial_html.lower()
    report = service.load_trial("run-a-trial-0001")
    assert report.effective_config["target"]["model"] == "model-a"
    assert report.run_facts["prepared_dataset_identity"] == "dataset-1"
    assert report.trial_facts["allocation"]["allocation_hash"] == "allocation-1"
    assert not hasattr(report, "manifest")
    summary = json.loads(capsys.readouterr().out)
    assert summary["artifacts"] == [
        {
            "format": "html",
            "path": str(output),
            "sha256": summary["artifacts"][0]["sha256"],
        }
    ]
    assert len(summary["artifacts"][0]["sha256"]) == 64


def test_console_report_reads_persisted_artifact_and_allocation_facts(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    stream = StringIO()
    result = SimpleNamespace(
        run_id="run-a",
        result_db=database,
        trials=(SimpleNamespace(trial_id="run-a-trial-0001"),),
    )

    _print_persisted_facts(
        Console(file=stream, width=160, color_system=None, force_terminal=False), result
    )

    rendered = stream.getvalue()
    assert "Persisted Run and Trial Facts" in rendered
    assert "dataset-1" in rendered
    assert "run-a-selection" in rendered
    assert "run-a-selection-workload" in rendered
    assert "allocation-1" in rendered


def test_adaptive_run_report_reads_each_completed_trial_from_dedicated_facts(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path / "results.db")
    _insert_run(
        database,
        "adaptive-run",
        model="model-a",
        trial_id="adaptive-trial-1",
        workload_config={"concurrency": 1},
    )
    for concurrency in (3, 2):
        trial_id = f"adaptive-trial-{concurrency}"
        ingestion = PersistedFactIngestion(ResultDatabase(database))
        ingestion.begin_trial(
            trial_id,
            "adaptive-run",
            workload_kind="fixed-concurrency",
            config={"concurrency": concurrency},
            projection_policy={"steady": STEADY_POLICY},
            trial_facts=trial_facts(selection_id=f"adaptive-selection-{concurrency}"),
        )
        with sqlite3.connect(database) as connection:
            connection.execute(
                "UPDATE trials SET status='completed', completed_at=CURRENT_TIMESTAMP "
                "WHERE trial_id=?",
                (trial_id,),
            )

    service = ReportQueryService(database)
    reports = tuple(
        service.load_trial(trial_id)
        for trial_id in ("adaptive-trial-1", "adaptive-trial-3", "adaptive-trial-2")
    )

    assert [report.workload_config["concurrency"] for report in reports] == [1, 3, 2]
    assert [report.trial_facts["selection_id"] for report in reports] == [
        "adaptive-run-selection",
        "adaptive-selection-3",
        "adaptive-selection-2",
    ]
    assert all(report.run_facts["prepared_dataset_identity"] == "dataset-1" for report in reports)


def test_interrupted_run_requires_explicit_audit_export(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE runs SET status='interrupted', error='client process stopped' "
            "WHERE run_id='run-a'"
        )
    rejected = tmp_path / "rejected.html"

    assert (
        main(
            [
                "export",
                "--db",
                str(database),
                "--run-id",
                "run-a",
                "--format",
                "html",
                "--output",
                str(rejected),
            ]
        )
        == 2
    )
    assert not rejected.exists()

    audit = tmp_path / "audit.html"
    assert (
        main(
            [
                "export",
                "--db",
                str(database),
                "--run-id",
                "run-a",
                "--include-interrupted",
                "--format",
                "html",
                "--output",
                str(audit),
            ]
        )
        == 0
    )
    rendered = audit.read_text(encoding="utf-8")
    assert "AUDIT ONLY" in rendered
    assert "interrupted" in rendered


def test_repeated_exports_append_execution_facts_without_mutating_run_facts(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path / "results.db")
    outputs = (tmp_path / "first.html", tmp_path / "second.html")
    for output in outputs:
        assert (
            main(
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
            )
            == 0
        )

    with sqlite3.connect(database) as connection:
        run_facts_json = connection.execute(
            "SELECT route_facts_json FROM runs WHERE run_id='run-a'"
        ).fetchone()[0]
    with sqlite3.connect(_post_process_database(database)) as connection:
        executions = connection.execute(
            "SELECT execution_id, status, implementation_identity, config_json, "
            "artifact_identity "
            "FROM post_process_executions ORDER BY rowid"
        ).fetchall()

    assert json.loads(run_facts_json) == {"platform": "test", "tool_version": "ticket-20"}
    assert len(executions) == 2
    assert executions[0][0] != executions[1][0]
    assert [row[1] for row in executions] == ["succeeded", "succeeded"]
    assert {row[2] for row in executions} == {"html@1"}
    configs = [json.loads(row[3]) for row in executions]
    assert [item["output"] for item in configs] == [str(output) for output in outputs]
    assert all(
        item["comparison"] is True
        and item["format"] == "html"
        and "metrics" not in item
        and item["title"] == "Run run-a - benchmark report"
        for item in configs
    )
    assert all(len(row[4]) == 64 for row in executions)


def test_duplicate_run_ids_create_one_failed_execution(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    output = tmp_path / "comparison.html"

    assert (
        main(
            [
                "export",
                "--db",
                str(database),
                "--run-ids",
                "run-a,run-a",
                "--format",
                "html",
                "--output",
                str(output),
            ]
        )
        == 2
    )

    with sqlite3.connect(_post_process_database(database)) as connection:
        executions = connection.execute(
            "SELECT projection_id, status, diagnostic FROM post_process_executions ORDER BY rowid"
        ).fetchall()

    assert len(executions) == 1
    assert executions[0][0]
    assert executions[0][1:] == ("failed", "ValueError (details redacted)")


def test_missing_run_tag_is_an_input_error(tmp_path: Path, capsys) -> None:
    database = _database(tmp_path / "results.db")

    assert (
        main(
            [
                "export",
                "--db",
                str(database),
                "--run-id",
                "run-a",
                "--group-by-run-tag",
            ]
        )
        == 2
    )
    assert "no matching run tags" in capsys.readouterr().err


def test_export_hash_failure_records_failed_terminal_execution(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    database = _database(tmp_path / "results.db")
    output = tmp_path / "report.html"
    original_open = Path.open

    def fail_artifact_read(path, mode="r", *args, **kwargs):
        if path == output and mode == "rb":
            raise OSError("artifact became unreadable")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_artifact_read)
    assert (
        main(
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
        )
        == 1
    )
    assert "artifact became unreadable" in capsys.readouterr().err

    with sqlite3.connect(_post_process_database(database)) as connection:
        assert connection.execute(
            "SELECT status, diagnostic FROM post_process_executions"
        ).fetchall() == [("failed", "OSError (details redacted)")]


def test_export_publication_failure_cleans_temporary_and_records_terminal_execution(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    database = _database(tmp_path / "results.db")
    output = tmp_path / "report.html"
    temporary = output.with_suffix(".html.tmp")
    original_replace = Path.replace

    def fail_publication(path, target):
        if path == temporary and target == output:
            raise OSError("artifact publication failed")
        return original_replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_publication)
    assert (
        main(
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
        )
        == 1
    )
    assert "artifact publication failed" in capsys.readouterr().err

    assert not output.exists()
    assert not temporary.exists()
    with sqlite3.connect(_post_process_database(database)) as connection:
        assert connection.execute(
            "SELECT status, diagnostic FROM post_process_executions"
        ).fetchall() == [("failed", "OSError (details redacted)")]


def test_comparison_export_failure_preserves_already_completed_execution(
    tmp_path: Path, monkeypatch
) -> None:
    database = _database(tmp_path / "results.db")
    _insert_run(database, "run-b", trial_id="trial-b")

    def fail_export(*_args, **_kwargs):
        raise OSError("comparison export failed")

    monkeypatch.setattr(ReportQueryService, "export_comparison", fail_export)
    assert (
        main(
            [
                "export",
                "--db",
                str(database),
                "--run-ids",
                "run-a,run-b",
                "--format",
                "html",
                "--output",
                str(tmp_path / "comparison.html"),
            ]
        )
        == 1
    )

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT status FROM runs ORDER BY run_id").fetchall() == [
            ("completed",),
            ("completed",),
        ]
    with sqlite3.connect(_post_process_database(database)) as connection:
        assert connection.execute(
            "SELECT status, diagnostic FROM post_process_executions ORDER BY rowid"
        ).fetchall() == [("failed", "OSError (details redacted)")]


def test_comparison_export_setup_failure_records_terminal_execution(
    tmp_path: Path, monkeypatch
) -> None:
    database = _database(tmp_path / "results.db")
    _insert_run(database, "run-b", trial_id="trial-b")

    def fail_setup(*_args, **_kwargs):
        raise OSError("comparison setup failed")

    monkeypatch.setattr(ReportQueryService, "build_comparison", fail_setup)
    assert (
        main(
            [
                "export",
                "--db",
                str(database),
                "--run-ids",
                "run-a,run-b",
                "--format",
                "html",
                "--output",
                str(tmp_path / "comparison.html"),
            ]
        )
        == 1
    )

    with sqlite3.connect(_post_process_database(database)) as connection:
        assert connection.execute(
            "SELECT status, diagnostic FROM post_process_executions ORDER BY rowid"
        ).fetchall() == [("failed", "OSError (details redacted)")]


def test_report_query_uses_run_id_and_bounded_request_queries(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    service = ReportQueryService(database, fetch_batch_size=1)
    report = service.load_trial("run-a-trial-0001")
    assert report.run_id == "run-a"
    assert service.run_ids() == {"run-a"}
    assert service.run_ids_in_database_order() == ("run-a",)


def test_trial_csv_and_requests_csv_keep_distinct_granularity(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    trial_id = "run-a-trial-0001"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO trial_windows VALUES (?, 'overall', 0, 100, 100, 1, NULL, ?)",
            (trial_id, FORMULA_VERSION),
        )
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability,unavailable_reason) VALUES "
            "(?,'trial','','overall','ttft','std',?,'ms',?,?,?)",
            (
                (trial_id, None, FORMULA_VERSION, "unavailable", "insufficient_samples"),
                (trial_id, 999.0, "5", "available", None),
            ),
        )
        connection.executemany(
            "INSERT INTO logical_requests("
            "request_id,trial_id,phase,source_request_id,outcome,terminal_attempt_id,"
            "offered_ns,completed_ns,attempt_count,retry_count) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                ("accepted", trial_id, "measured", "source-a", "success", "attempt-a", 1, 9, 1, 0),
                ("rejected", trial_id, "measured", "source-r", "rejected", None, 2, 2, 0, 0),
            ),
        )
        connection.execute(
            "INSERT INTO request_results("
            "attempt_id,request_id,trial_id,phase,source_request_id,outcome,scheduled_ns,"
            "started_ns,first_output_ns,completed_ns,token_offsets_json,itl_ns_json,"
            "prompt_tokens,completion_tokens,cached_tokens,http_status,error_code,error_message) "
            "VALUES ('attempt-a','accepted',?,'measured','source-a','success',1,2,3,9,"
            "'[]','[]',10,4,2,200,NULL,NULL)",
            (trial_id,),
        )

    service = ReportQueryService(database, fetch_batch_size=1)
    statistics_output = service.export(trial_id, "csv", tmp_path / "statistics.csv")
    request_output = service.export(trial_id, "requests-csv", tmp_path / "requests.csv")

    with statistics_output.open(newline="", encoding="utf-8") as stream:
        statistics = list(csv.DictReader(stream))
    assert statistics
    assert "logical_request_id" not in statistics[0]
    ttft_std = next(
        row for row in statistics if row["metric"] == "ttft" and row["statistic"] == "std"
    )
    assert ttft_std["value"] == ""
    assert ttft_std["availability"] == "unavailable"
    assert ttft_std["unavailable_reason"] == "insufficient_samples"
    assert all(row["value"] != "999.0" for row in statistics)

    report = service.load_trial(trial_id)
    assert report.summary["metric_point_metadata"]["overall"]["ttft"]["std"] == {
        "availability": "unavailable",
        "unavailable_reason": "insufficient_samples",
    }
    assert "Unavailable (insufficient_samples)" in render_trial_html(report)

    with request_output.open(newline="", encoding="utf-8") as stream:
        requests = list(csv.DictReader(stream))
    assert [row["logical_request_id"] for row in requests] == ["accepted", "rejected"]
    assert requests[0]["attempt_id"] == "attempt-a"
    assert requests[0]["logical_outcome"] == requests[0]["attempt_outcome"] == "success"
    assert requests[1]["attempt_id"] == ""
    assert requests[1]["logical_outcome"] == "rejected"
    assert service.max_rows_buffered == 1


def test_trial_xlsx_separates_statistics_requests_and_metadata(tmp_path: Path) -> None:
    from openpyxl import load_workbook

    database = _database(tmp_path / "results.db")
    trial_id = "run-a-trial-0001"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO trial_windows VALUES (?, 'overall', 0, 100, 100, 1, NULL, ?)",
            (trial_id, FORMULA_VERSION),
        )
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability,unavailable_reason) VALUES "
            "(?,'trial','','overall','ttft','std',NULL,'ms',?,'unavailable',"
            "'insufficient_samples')",
            (trial_id, FORMULA_VERSION),
        )
        for request_id in ("request-a", "request-b"):
            connection.execute(
                "INSERT INTO logical_requests("
                "request_id,trial_id,phase,source_request_id,outcome,offered_ns,completed_ns,"
                "attempt_count,retry_count) VALUES (?,?,'measured',?,'rejected',1,1,0,0)",
                (request_id, trial_id, request_id),
            )

    service = ReportQueryService(database, fetch_batch_size=1, xlsx_sheet_rows=2)
    output = service.export(trial_id, "xlsx", tmp_path / "trial.xlsx")
    workbook = load_workbook(output, read_only=True, data_only=True)

    assert workbook.sheetnames == [
        "metric_statistics",
        "metadata",
        "request_details",
        "request_details_2",
    ]
    statistics = list(workbook["metric_statistics"].iter_rows(values_only=True))
    header = {name: index for index, name in enumerate(statistics[0])}
    ttft_std = next(
        row
        for row in statistics[1:]
        if row[header["metric"]] == "ttft" and row[header["statistic"]] == "std"
    )
    assert ttft_std[header["value"]] is None
    assert ttft_std[header["availability"]] == "unavailable"
    assert ttft_std[header["unavailable_reason"]] == "insufficient_samples"
    metadata = dict(
        cast(Iterable[tuple[str, str]], workbook["metadata"].iter_rows(min_row=2, values_only=True))
    )
    assert metadata["run_id"] == "run-a"
    assert metadata["trial_id"] == trial_id
    assert metadata["workload_kind"] == "fixed-concurrency"
    assert json.loads(metadata["workload_config"]) == {"concurrency": 2}
    for name in ("request_details", "request_details_2"):
        rows = list(workbook[name].iter_rows(values_only=True))
        assert rows[0][0] == "logical_request_id"
        assert len(rows) == 2


def test_report_query_exposes_only_canonical_metric_point_summary(tmp_path: Path) -> None:
    database = tmp_path / "metric-points.db"
    _insert_run(database, "run-a", trial_id="trial-a")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO metric_points(trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "trial-a",
                "trial",
                "",
                "overall",
                "workload_rps",
                "value",
                3.5,
                "req/s",
                FORMULA_VERSION,
            ),
        )
        connection.execute(
            "INSERT INTO request_results("
            "attempt_id,request_id,trial_id,phase,source_request_id,outcome,scheduled_ns,"
            "started_ns,first_output_ns,completed_ns,token_offsets_json,itl_ns_json,"
            "prompt_tokens,completion_tokens,cached_tokens) VALUES "
            "('raw-attempt','raw-request','trial-a','measured','raw-source','success',"
            "1,2,3,4,'[]','[]',10,5,0)"
        )
    report = ReportQueryService(database).load_trial("trial-a")
    assert set(report.summary) == {
        "window_metrics",
        "metric_point_metadata",
        "window_metadata",
    }
    assert report.summary["window_metrics"]["overall"]["workload_rps"] == {"value": 3.5}
    assert not hasattr(report, "distributions")


def test_multi_run_comparison_aligns_canonical_run_ids(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    _insert_run(
        database,
        "run-b",
        model="model-b",
        workload_config={"concurrency": 2},
    )
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "run-b-trial-0001",
                "trial",
                "",
                "overall",
                "request_throughput",
                "value",
                5.0,
                "req/s",
                FORMULA_VERSION,
            ),
        )
    report = ReportQueryService(database).build_comparison(("run-a", "run-b"))
    assert report.run_ids == ("run-a", "run-b")
    run_b_throughput = next(
        item
        for item in report.statistics
        if item.run_id == "run-b" and item.metric == "request_throughput"
    )
    assert run_b_throughput.baseline_trial_id == "run-a-trial-0001"


def test_comparison_csv_aligns_all_current_statistics_to_the_first_run(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path / "results.db")
    _insert_run(
        database,
        "run-b",
        model="model-b",
        workload_config={"concurrency": 2},
    )
    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability,unavailable_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                (
                    "run-a-trial-0001",
                    "trial",
                    "",
                    "overall",
                    "ttft",
                    "am",
                    100.0,
                    "ms",
                    FORMULA_VERSION,
                    "available",
                    None,
                ),
                (
                    "run-b-trial-0001",
                    "trial",
                    "",
                    "overall",
                    "ttft",
                    "am",
                    150.0,
                    "ms",
                    FORMULA_VERSION,
                    "available",
                    None,
                ),
                (
                    "run-a-trial-0001",
                    "trial",
                    "",
                    "overall",
                    "retry_rate",
                    "value",
                    0.0,
                    "ratio",
                    FORMULA_VERSION,
                    "available",
                    None,
                ),
                (
                    "run-b-trial-0001",
                    "trial",
                    "",
                    "overall",
                    "retry_rate",
                    "value",
                    0.5,
                    "ratio",
                    FORMULA_VERSION,
                    "available",
                    None,
                ),
                (
                    "run-b-trial-0001",
                    "trial",
                    "",
                    "last30s",
                    "e2e",
                    "p99",
                    900.0,
                    "ms",
                    FORMULA_VERSION,
                    "available",
                    None,
                ),
                (
                    "run-a-trial-0001",
                    "sweep-point",
                    "run-a-point-0001",
                    "overall",
                    "request_throughput",
                    "value_median",
                    10.0,
                    "req/s",
                    "repetition-v2",
                    "available",
                    None,
                ),
                (
                    "run-b-trial-0001",
                    "sweep-point",
                    "run-b-point-0001",
                    "overall",
                    "request_throughput",
                    "value_median",
                    12.0,
                    "req/s",
                    "repetition-v2",
                    "available",
                    None,
                ),
                (
                    "run-a-trial-0001",
                    "sweep-point",
                    "run-a-point-0001",
                    "overall",
                    "repetition_qualified",
                    "value",
                    1.0,
                    "boolean",
                    "repetition-v2",
                    "available",
                    None,
                ),
                (
                    "run-b-trial-0001",
                    "sweep-point",
                    "run-b-point-0001",
                    "overall",
                    "repetition_qualified",
                    "value",
                    1.0,
                    "boolean",
                    "repetition-v2",
                    "available",
                    None,
                ),
                (
                    "run-b-trial-0001",
                    "trial",
                    "",
                    "overall",
                    "obsolete",
                    "value",
                    1.0,
                    "count",
                    "5",
                    "available",
                    None,
                ),
            ),
        )

    service = ReportQueryService(database, fetch_batch_size=1)
    output = service.export_comparison(("run-a", "run-b"), "csv", tmp_path / "comparison.csv")
    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))

    assert "obsolete" not in {row["metric"] for row in rows}
    assert {"ttft", "retry_rate", "e2e", "request_throughput"} <= {row["metric"] for row in rows}
    ttft = next(
        row
        for row in rows
        if row["run_id"] == "run-b"
        and row["scope"] == "trial"
        and row["metric"] == "ttft"
        and row["statistic"] == "am"
    )
    assert ttft["run_status"] == "completed"
    assert ttft["model"] == "model-b"
    assert ttft["trial_id"] == "run-b-trial-0001"
    assert ttft["baseline_run_id"] == "run-a"
    assert ttft["baseline_trial_id"] == "run-a-trial-0001"
    assert ttft["pct_change_from_baseline"] == "50.0"
    assert ttft["pct_change_availability"] == "available"

    point = next(
        row
        for row in rows
        if row["run_id"] == "run-b"
        and row["scope"] == "sweep-point"
        and row["metric"] == "request_throughput"
    )
    assert point["scope_id"] == "run-b-point-0001"
    assert point["baseline_scope_id"] == "run-a-point-0001"
    assert float(point["pct_change_from_baseline"]) == pytest.approx(20.0)

    zero_baseline = next(
        row for row in rows if row["run_id"] == "run-b" and row["metric"] == "retry_rate"
    )
    assert zero_baseline["pct_change_from_baseline"] == ""
    assert zero_baseline["pct_change_availability"] == "unavailable"
    assert zero_baseline["pct_change_unavailable_reason"] == "zero_baseline"

    missing_baseline = next(
        row for row in rows if row["run_id"] == "run-b" and row["metric"] == "e2e"
    )
    assert missing_baseline["baseline_trial_id"] == ""
    assert missing_baseline["pct_change_from_baseline"] == ""
    assert missing_baseline["pct_change_unavailable_reason"] == "missing_baseline"
    assert service.max_rows_buffered == 1


def test_comparison_html_and_xlsx_separate_point_and_trial_statistics(
    tmp_path: Path,
) -> None:
    from openpyxl import load_workbook

    database = _database(tmp_path / "results.db")
    _insert_run(
        database,
        "run-b",
        model="model-b",
        workload_config={"concurrency": 2},
    )
    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES (?,?,?,?,?,?,?,?,?)",
            (
                (
                    "run-a-trial-0001",
                    "sweep-point",
                    "run-a-point",
                    "overall",
                    "request_throughput",
                    "value_median",
                    10.0,
                    "req/s",
                    "repetition-v2",
                ),
                (
                    "run-b-trial-0001",
                    "sweep-point",
                    "run-b-point",
                    "overall",
                    "request_throughput",
                    "value_median",
                    12.0,
                    "req/s",
                    "repetition-v2",
                ),
                (
                    "run-a-trial-0001",
                    "sweep-point",
                    "run-a-point",
                    "overall",
                    "repetition_qualified",
                    "value",
                    1.0,
                    "boolean",
                    "repetition-v2",
                ),
                (
                    "run-b-trial-0001",
                    "sweep-point",
                    "run-b-point",
                    "overall",
                    "repetition_qualified",
                    "value",
                    1.0,
                    "boolean",
                    "repetition-v2",
                ),
                (
                    "run-b-trial-0001",
                    "trial",
                    "",
                    "steady_strip_10pct",
                    "tpot",
                    "twm",
                    8.0,
                    "ms/token",
                    FORMULA_VERSION,
                ),
            ),
        )

    service = ReportQueryService(database)
    html_output = service.export_comparison(
        ("run-a", "run-b"), "html", tmp_path / "comparison.html"
    )
    rendered = html_output.read_text(encoding="utf-8")
    assert "Point Summary / Sweep Point robust evidence" in rendered
    assert "Trial Statistics" in rendered
    assert 'id="filter" type="search"' in rendered
    assert 'data-search="fixed-concurrency' in rendered
    assert "run-a-point" in rendered
    assert "run-b-point" in rendered

    xlsx_output = service.export_comparison(
        ("run-a", "run-b"), "xlsx", tmp_path / "comparison.xlsx"
    )
    workbook = load_workbook(xlsx_output, read_only=True, data_only=True)
    assert workbook.sheetnames[:2] == ["point_summary", "trial_statistics"]
    point_rows = list(workbook["point_summary"].iter_rows(values_only=True))
    point_header = {name: index for index, name in enumerate(point_rows[0])}
    run_b_point = next(
        row
        for row in point_rows[1:]
        if row[point_header["run_id"]] == "run-b"
        and row[point_header["metric"]] == "request_throughput"
    )
    assert run_b_point[point_header["baseline_trial_id"]] == "run-a-trial-0001"
    assert run_b_point[point_header["baseline_scope_id"]] == "run-a-point"
    assert run_b_point[point_header["pct_change_from_baseline"]] == pytest.approx(20.0)


def test_comparison_trial_statistics_align_by_repetition_identity(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "results.db")
    facts = PersistedFactIngestion(database)
    for run_id, model in (("run-a", "model-a"), ("run-b", "model-b")):
        facts.begin_run(
            run_id,
            effective_config={"target": {"model": model}},
            run_facts=run_facts(),
        )
        for repetition in (1, 2):
            trial_id = f"{run_id}-rep-{repetition}"
            facts.begin_trial(
                trial_id,
                run_id,
                workload_kind="fixed-concurrency",
                config={"concurrency": 4},
                projection_policy={
                    "steady": STEADY_POLICY,
                    "sweep_point_id": f"{run_id}-point",
                    "repetition_index": repetition,
                },
                trial_facts=trial_facts(selection_id=f"{trial_id}-selection"),
            )
    with database.connect() as connection:
        connection.execute("UPDATE runs SET status='completed'")
        connection.execute("UPDATE trials SET status='completed'")
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES (?,'trial','','overall','ttft','am',?,'ms',?)",
            (
                ("run-a-rep-1", 10.0, FORMULA_VERSION),
                ("run-a-rep-2", 20.0, FORMULA_VERSION),
                ("run-b-rep-1", 15.0, FORMULA_VERSION),
                ("run-b-rep-2", 10.0, FORMULA_VERSION),
            ),
        )
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES (?,'sweep-point',?,'overall','repetition_qualified','value',"
            "1,'boolean','repetition-v2')",
            (
                ("run-a-rep-1", "run-a-point"),
                ("run-b-rep-1", "run-b-point"),
            ),
        )

    output = ReportQueryService(database.path).export_comparison(
        ("run-a", "run-b"), "csv", tmp_path / "repetitions.csv"
    )
    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))

    run_b_trials = {
        row["trial_id"]: row for row in rows if row["run_id"] == "run-b" and row["scope"] == "trial"
    }
    assert run_b_trials["run-b-rep-1"]["baseline_trial_id"] == "run-a-rep-1"
    assert run_b_trials["run-b-rep-1"]["pct_change_from_baseline"] == "50.0"
    assert run_b_trials["run-b-rep-2"]["baseline_trial_id"] == "run-a-rep-2"
    assert run_b_trials["run-b-rep-2"]["pct_change_from_baseline"] == "-50.0"


def test_export_executes_resolved_binding_without_registry_lookup(
    tmp_path: Path, monkeypatch
) -> None:
    database = _database(tmp_path / "results.db")
    plugin = exporter_bindings(("html",), comparison=True)[0]

    def _boom() -> dict:
        raise AssertionError("export must execute its resolved binding")

    monkeypatch.setattr("perf_benchmark.results.reports.exporter_definitions", _boom)
    output = ReportQueryService(database).export_comparison(
        ("run-a",), "html", tmp_path / "bound.html", plugin=plugin
    )

    assert output.exists()


def test_comparison_html_streams_to_the_atomic_output(tmp_path: Path, monkeypatch) -> None:
    database = _database(tmp_path / "results.db")
    output = tmp_path / "comparison.html"
    original_write_text = Path.write_text

    def reject_whole_document_write(path, *_args, **_kwargs):
        if path == output.with_suffix(".html.tmp"):
            raise AssertionError("comparison HTML must stream instead of materializing one string")
        return original_write_text(path, *_args, **_kwargs)

    monkeypatch.setattr(Path, "write_text", reject_whole_document_write)

    ReportQueryService(database).export_comparison(("run-a",), "html", output)

    assert "run-a-trial-0001" in output.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("limit_name", "message"),
    (
        ("MAX_COMPARISON_TRIALS", "Trial envelope"),
        ("MAX_COMPARISON_BYTES", "fact envelope"),
    ),
)
def test_comparison_rejects_unbounded_facts_before_materializing(
    tmp_path: Path, monkeypatch, limit_name: str, message: str
) -> None:
    database = _database(tmp_path / "results.db")
    monkeypatch.setattr(f"perf_benchmark.results.reports.{limit_name}", 0)

    with pytest.raises(ValueError, match=message):
        ReportQueryService(database).build_comparison(("run-a",))
