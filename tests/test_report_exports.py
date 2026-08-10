from __future__ import annotations

import json
import sqlite3
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from result_facts_support import run_facts, trial_facts
from perf_benchmark.cli import main
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.reports import (
    EXPORTERS,
    ReportQueryService,
    exporter_bindings,
)
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.reporting.console import _print_persisted_facts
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
    assert "manifest" not in rendered.lower()
    service = ReportQueryService(database)
    detail = service.export("run-a-trial-0001", "html", tmp_path / "trial.html")
    trial_html = detail.read_text(encoding="utf-8")
    assert "Run facts" in trial_html and "Trial facts" in trial_html
    assert "Prepared Dataset" in trial_html and "dataset-1" in trial_html
    assert "run-a-selection-artifact" in trial_html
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
    assert "run-a-selection-artifact" in rendered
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
            str(rejected),
        ]
    ) == 2
    assert not rejected.exists()

    audit = tmp_path / "audit.html"
    assert main(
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
    ) == 0
    rendered = audit.read_text(encoding="utf-8")
    assert "AUDIT ONLY" in rendered
    assert "interrupted" in rendered


def test_repeated_exports_append_execution_facts_without_mutating_run_facts(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path / "results.db")
    outputs = (tmp_path / "first.html", tmp_path / "second.html")
    for output in outputs:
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
        and item["metrics"]
        and item["title"] == "Run run-a - benchmark report"
        for item in configs
    )
    assert all(len(row[4]) == 64 for row in executions)


def test_duplicate_run_ids_create_one_failed_execution(tmp_path: Path) -> None:
    database = _database(tmp_path / "results.db")
    output = tmp_path / "comparison.html"

    assert main(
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
    ) == 2

    with sqlite3.connect(_post_process_database(database)) as connection:
        executions = connection.execute(
            "SELECT projection_id, status, diagnostic FROM post_process_executions ORDER BY rowid"
        ).fetchall()

    assert len(executions) == 1
    assert executions[0][0]
    assert executions[0][1:] == ("failed", "ValueError (details redacted)")


def test_missing_run_tag_is_an_input_error(tmp_path: Path, capsys) -> None:
    database = _database(tmp_path / "results.db")

    assert main(
        [
            "export",
            "--db",
            str(database),
            "--run-id",
            "run-a",
            "--group-by-run-tag",
        ]
    ) == 2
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
    ) == 1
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
    ) == 1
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
        assert connection.execute(
            "SELECT status FROM runs ORDER BY run_id"
        ).fetchall() == [("completed",), ("completed",)]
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
                "export", "--db", str(database), "--run-ids", "run-a,run-b",
                "--format", "html", "--output", str(tmp_path / "comparison.html"),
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


def test_report_query_builds_summary_from_metric_points_without_summary_json(tmp_path: Path) -> None:
    database = tmp_path / "metric-points.db"
    _insert_run(database, "run-a", trial_id="trial-a")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO metric_points(trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "trial-a", "trial", "", "overall", "request_throughput", "value",
                3.5, "req/s", FORMULA_VERSION,
            ),
        )
    report = ReportQueryService(database).load_trial("trial-a")
    assert report.summary["request_throughput"] == 3.5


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
                "run-b-trial-0001", "trial", "", "overall", "request_throughput", "value",
                5.0, "req/s", FORMULA_VERSION,
            ),
        )
    report = ReportQueryService(database).build_comparison(("run-a", "run-b"))
    assert report.run_ids == ("run-a", "run-b")
    assert report.rows[0].cells[0].trial_id == "run-a-trial-0001"


def test_export_executes_resolved_binding_without_registry_lookup(
    tmp_path: Path, monkeypatch
) -> None:
    database = _database(tmp_path / "results.db")
    plugin = exporter_bindings(("html",), comparison=True)[0]

    def fail_resolve(_name):
        raise AssertionError("export must execute its resolved binding")

    monkeypatch.setattr(EXPORTERS, "resolve", fail_resolve)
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
