from __future__ import annotations

import csv
import json
import sqlite3
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest

from perf_benchmark.cli import main
from perf_benchmark.results.comparison import resolve_metrics
from perf_benchmark.results.reports import REQUEST_COLUMNS, ReportService
from perf_benchmark.results.store import SqliteResultStore


def _result_database(path: Path, count: int = 250) -> Path:
    store = SqliteResultStore(path)
    store.begin_run(
        "run",
        effective_config={"target": {"api_key": "**********", "model": "m"}},
        manifest={"dataset": "hash"},
    )
    store.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"concurrency": 2},
    )
    with sqlite3.connect(path) as connection:
        connection.executemany(
            """
            INSERT INTO request_results(
              request_id, attempt_id, trial_id, source_request_id,
              session_id, turn_id, outcome, scheduled_ns, started_ns,
              first_output_ns, completed_ns, token_offsets_json,
              prompt_tokens, completion_tokens, cached_tokens,
              http_status, error_code, error_message
            ) VALUES (?, ?, 'trial', ?, NULL, NULL, 'success', 0, 1, 2, 3,
                      '[]', ?, ?, 0, 200, NULL, NULL)
            """,
            [
                (
                    f"request-{index:04d}",
                    f"attempt-{index:04d}",
                    f"source-{index:04d}",
                    index % 101,
                    index % 37,
                )
                for index in range(count)
            ],
        )
        connection.executemany(
            "INSERT INTO metric_samples(trial_id, request_id, metric, value, formula_version) "
            "VALUES ('trial', ?, 'ttft_ms', ?, '1')",
            [(f"request-{index:04d}", float(index % 211)) for index in range(count)],
        )
        connection.execute(
            "UPDATE trials SET status='completed', summary_json=? WHERE trial_id='trial'",
            (
                json.dumps(
                    {
                        "total": count,
                        "succeeded": count,
                        "failed": 0,
                        "request_throughput": 12.5,
                        "ttft": {"p50": 1.0, "p95": 2.0},
                        "e2e": {"p50": 2.0, "p95": 3.0},
                    }
                ),
            ),
        )
    return path


def test_csv_export_streams_stable_request_schema(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db")
    output = tmp_path / "requests.csv"

    service = ReportService(database, fetch_batch_size=17)
    exported = service.export("trial", "csv", output)

    assert exported == output
    assert service.max_rows_buffered == 17
    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 250
    assert list(rows[0]) == [
        "request_id",
        "attempt_id",
        "source_request_id",
        "session_id",
        "turn_id",
        "phase",
        "outcome",
        "scheduled_ns",
        "started_ns",
        "first_output_ns",
        "completed_ns",
        "prompt_tokens",
        "completion_tokens",
        "cached_tokens",
        "http_status",
        "error_code",
        "error_message",
    ]
    assert rows[0]["request_id"] == "request-0000"


def test_request_query_filters_persisted_phase_and_preserves_attempt_id(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE request_results SET phase='drain' WHERE request_id='request-0000'"
        )

    rows = list(ReportService(database).request_rows("trial", "drain"))

    assert len(rows) == 1
    record = dict(zip(REQUEST_COLUMNS, rows[0]))
    assert (record["request_id"], record["attempt_id"], record["phase"]) == (
        "request-0000",
        "attempt-0000",
        "drain",
    )


def test_html_report_contains_aggregates_not_request_details(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db")
    output = tmp_path / "summary.html"

    ReportService(database).export("trial", "html", output)
    html = output.read_text(encoding="utf-8")

    assert "fixed-concurrency" in html
    assert "12.5" in html
    assert "dataset" in html
    assert "request-0000" not in html
    assert "source-0000" not in html
    assert "**********" in html


def test_html_report_uses_bounded_sql_histograms(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db", count=10_000)
    output = tmp_path / "distribution.html"
    service = ReportService(database, histogram_bins=12)

    report = service.load_trial("trial")
    service.export("trial", "html", output)

    by_metric = {item.metric: item for item in report.distributions}
    assert {"input_tokens", "output_tokens", "ttft_ms"} <= set(by_metric)
    assert all(len(item.bins) <= 12 for item in report.distributions)
    assert sum(item.count for item in by_metric["input_tokens"].bins) == 10_000
    assert sum(item.count for item in by_metric["ttft_ms"].bins) == 10_000
    rendered = output.read_text(encoding="utf-8")
    assert 'data-metric="input_tokens"' in rendered
    assert 'data-metric="ttft_ms"' in rendered
    assert rendered.count('class="histogram-bin"') <= len(report.distributions) * 12
    assert "request-9999" not in rendered


def test_export_cli_operates_on_completed_database(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db", count=3)
    output = tmp_path / "requests.csv"

    exit_code = main(
        [
            "export",
            "--db",
            str(database),
            "--trial-id",
            "trial",
            "--format",
            "csv",
            "--output",
            str(output),
        ]
    )

    assert exit_code == 0
    assert output.exists()


def test_run_id_exports_completed_run_history_to_html(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db", count=3)
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE runs SET status='completed'")
    output = tmp_path / "case-history.html"

    exit_code = main(
        ["export", "--db", str(database), "--run-id", "run", "--output", str(output)]
    )

    rendered = output.read_text(encoding="utf-8")
    assert exit_code == 0
    assert "Run run — benchmark report" in rendered
    assert "1 runs · 1 workload scenarios" in rendered
    assert "trimmed_mean_10pct_decode_throughput" in rendered


def test_export_failure_is_post_process_fact_without_invalidating_run(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db", count=3)
    destination = tmp_path / "occupied.html"
    destination.mkdir()
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE runs SET status='completed'")

    with pytest.raises(OSError):
        main(
            [
                "export",
                "--db",
                str(database),
                "--trial-id",
                "trial",
                "--format",
                "html",
                "--output",
                str(destination),
            ]
        )

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "completed"
        kind, status, error = connection.execute(
            "SELECT kind, status, error FROM post_process_results"
        ).fetchone()
    assert (kind, status) == ("report", "failed")
    assert error


def test_xlsx_export_is_write_only_and_splits_at_sheet_limit(tmp_path: Path) -> None:
    openpyxl = __import__("openpyxl")
    database = _result_database(tmp_path / "results.db", count=25)
    output = tmp_path / "requests.xlsx"
    service = ReportService(
        database,
        fetch_batch_size=4,
        xlsx_sheet_rows=11,
    )

    service.export("trial", "xlsx", output)

    assert service.max_rows_buffered == 4
    workbook = openpyxl.load_workbook(output, read_only=True)
    try:
        assert workbook.sheetnames == ["requests-1", "requests-2", "requests-3"]
        assert [sum(1 for _row in sheet.values) for sheet in workbook.worksheets] == [
            11,
            11,
            6,
        ]
        assert next(workbook["requests-2"].values) == REQUEST_COLUMNS
    finally:
        workbook.close()


def test_multi_run_comparison_aligns_scenarios_for_csv_and_html(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db", count=3)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO runs(run_id, status, effective_config_json, manifest_json) "
            "VALUES ('candidate', 'completed', ?, '{}')",
            (json.dumps({"target": {"model": "candidate-model"}}),),
        )
        for trial_id, concurrency, throughput in (
            ("candidate-2", 2, 18.0),
            ("candidate-4", 4, 27.0),
        ):
            connection.execute(
                "INSERT INTO trials(trial_id, run_id, status, workload_kind, "
                "workload_config_json, summary_json) "
                "VALUES (?, 'candidate', 'completed', 'fixed-concurrency', ?, ?)",
                (
                    trial_id,
                    json.dumps({"concurrency": concurrency}),
                    json.dumps(
                        {
                            "request_throughput": throughput,
                            "output_token_throughput": throughput * 10,
                            "ttft": {"p95": 20 / concurrency},
                            "e2e": {"p95": 100 / concurrency},
                        }
                    ),
                ),
            )

    service = ReportService(database)
    report = service.build_comparison(("run", "candidate"))
    csv_output = service.export_comparison(("run", "candidate"), "csv", tmp_path / "comparison.csv")
    html_output = service.export_comparison(
        ("run", "candidate"), "html", tmp_path / "comparison.html"
    )

    assert report.run_ids == ("run", "candidate")
    assert len(report.rows) == 2
    concurrency_two = next(row for row in report.rows if row.workload_config["concurrency"] == 2)
    assert [cell.trial_id if cell else None for cell in concurrency_two.cells] == [
        "trial",
        "candidate-2",
    ]
    concurrency_four = next(row for row in report.rows if row.workload_config["concurrency"] == 4)
    assert concurrency_four.cells[0] is None
    assert concurrency_four.cells[1].metrics["request_throughput"] == 27.0
    assert "candidate-4" in csv_output.read_text(encoding="utf-8")
    rendered = html_output.read_text(encoding="utf-8")
    assert "candidate-model" in rendered
    assert "27" in rendered


def test_export_cli_supports_multi_run_comparison(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db", count=3)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO runs(run_id, status, effective_config_json, manifest_json) "
            "VALUES ('candidate', 'completed', ?, '{}')",
            (json.dumps({"target": {"model": "candidate-model"}}),),
        )
        connection.execute(
            "INSERT INTO trials(trial_id, run_id, status, workload_kind, "
            "workload_config_json, summary_json) VALUES "
            "('candidate-trial', 'candidate', 'completed', 'fixed-concurrency', ?, ?)",
            (json.dumps({"concurrency": 2}), json.dumps({"request_throughput": 9.0})),
        )
    output = tmp_path / "comparison.csv"

    assert (
        main(
            [
                "export",
                "--db",
                str(database),
                "--run-ids",
                "run,candidate",
                "--format",
                "csv",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert "candidate-trial" in output.read_text(encoding="utf-8")


def test_legacy_export_options_use_canonical_query_model(tmp_path: Path) -> None:
    database = _result_database(tmp_path / "results.db", count=3)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO runs(run_id, status, effective_config_json, manifest_json) "
            "VALUES ('candidate', 'completed', ?, '{}')",
            (json.dumps({"target": {"model": "candidate-model"}}),),
        )
        connection.execute(
            "INSERT INTO trials(trial_id, run_id, status, workload_kind, "
            "workload_config_json, summary_json) VALUES "
            "('candidate-trial', 'candidate', 'completed', 'fixed-concurrency', ?, ?)",
            (
                json.dumps({"concurrency": 2}),
                json.dumps({"ttft": {"p90": 7.0}, "decode_throughput": {"mean": 22.0}}),
            ),
        )
    csv_output, xlsx_output = tmp_path / "comparison.csv", tmp_path / "comparison.xlsx"

    assert (
        main(
            [
                "export",
                "--source",
                "sqlite",
                "--db-path",
                str(database),
                "--cases",
                "run",
                "candidate",
                "--focus",
                "candidate",
                "--metric-stats",
                "ttft:P90",
                "decode:mean",
                "--csv-output",
                str(csv_output),
                "--excel-output",
                str(xlsx_output),
            ]
        )
        == 0
    )

    rows = list(csv.DictReader(csv_output.open(encoding="utf-8")))
    assert list(rows[0])[5:7] == ["P90_TTFT", "mean_decode_throughput"]
    assert rows[0]["run_id"] == "candidate"
    assert rows[0]["P90_TTFT"] == "7.0"
    workbook = __import__("openpyxl").load_workbook(xlsx_output, read_only=True)
    try:
        assert next(workbook["comparison"].values)[5:7] == ("P90_TTFT", "mean_decode_throughput")
    finally:
        workbook.close()


def test_legacy_csv_source_streams_through_canonical_query_model(tmp_path: Path) -> None:
    source = tmp_path / "legacy.csv"
    source.write_text(
        "case_id,batch,question_label,mean_TTFT,mean_decode_throughput,model\n"
        "base,1,short,12,9,base-model\n"
        "candidate,1,short,8,14,candidate-model\n"
        "base,2,long,20,7,base-model\n",
        encoding="utf-8",
    )
    output = tmp_path / "comparison.csv"

    assert (
        main(
            [
                "export",
                "--source",
                "file",
                "--file",
                str(source),
                "--cases",
                "candidate",
                "base",
                "--question-label",
                "short",
                "--metrics",
                "mean_TTFT",
                "mean_decode_throughput",
                "--slo-ttft",
                "10",
                "--slo-decode-tp",
                "10",
                "--csv-output",
                str(output),
            ]
        )
        == 0
    )

    rows = list(csv.DictReader(output.open(encoding="utf-8")))
    assert [(row["run_id"], row["mean_TTFT"]) for row in rows] == [
        ("candidate", "8.0"),
        ("base", "12.0"),
    ]
    assert float(rows[1]["mean_TTFT_pct_change"]) == pytest.approx(-100 / 3)
    assert [row["slo_max_concurrency"] for row in rows] == ["1.0", "0.0"]
    assert rows[0]["slo_ttft_limit_ms"] == "10.0"


def test_legacy_summary_sqlite_is_imported_without_eager_dataframe(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.db", tmp_path / "comparison.html"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE summary_data(case_id TEXT, batch INTEGER, P95_E2EL REAL)")
        connection.executemany(
            "INSERT INTO summary_data VALUES (?,?,?)", [("base", 1, 30.0), ("candidate", 1, 21.0)]
        )

    assert (
        main(
            [
                "export",
                "--source",
                "sqlite",
                "--db-path",
                str(source),
                "--cases",
                "candidate",
                "base",
                "--metric-stats",
                "e2el:P95",
                "--output",
                str(output),
            ]
        )
        == 0
    )

    rendered = output.read_text(encoding="utf-8")
    assert "P95_E2EL" in rendered and "21" in rendered and "30" in rendered


def test_legacy_run_tags_expand_to_explicit_series(tmp_path: Path) -> None:
    source, output = tmp_path / "tags.csv", tmp_path / "tags.csv.out"
    source.write_text(
        "case_id,batch,run_tag,mean_TTFT\n"
        "candidate,1,old,11\n"
        "candidate,1,new,8\n"
        "base,1,old,14\n"
        "base,1,new,12\n",
        encoding="utf-8",
    )

    assert (
        main(
            [
                "export",
                "--source",
                "file",
                "--file",
                str(source),
                "--cases",
                "candidate",
                "base",
                "--group-by-run-tag",
                "--run-tags",
                "new",
                "--metrics",
                "mean_TTFT",
                "--csv-output",
                str(output),
            ]
        )
        == 0
    )

    rows = list(csv.DictReader(output.open(encoding="utf-8")))
    assert [row["run_id"] for row in rows] == ["candidate::new", "base::new"]
    assert [row["mean_TTFT"] for row in rows] == ["8.0", "12.0"]


def test_legacy_mysql_source_fetches_batches_then_uses_canonical_model(
    tmp_path: Path,
    monkeypatch,
) -> None:
    selected = []
    rows = [
        {"case_id": "candidate", "batch": 1, "mean_TTFT": 8.0},
        {"case_id": "base", "batch": 1, "mean_TTFT": 12.0},
    ]

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def execute(self, query, params):
            selected.append((query, params))

        def fetchmany(self, _size):
            batch, rows[:] = rows[:1], rows[1:]
            return batch

    class Connection:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

    module = SimpleNamespace(
        cursors=SimpleNamespace(DictCursor=object),
        connect=lambda **_options: Connection(),
    )
    monkeypatch.setitem(sys.modules, "pymysql", module)
    output = tmp_path / "mysql.csv"

    assert (
        main(
            [
                "export",
                "--source",
                "mysql",
                "--db",
                "perf",
                "--cases",
                "candidate",
                "base",
                "--metrics",
                "mean_TTFT",
                "--csv-output",
                str(output),
            ]
        )
        == 0
    )

    assert "case_id IN (%s,%s)" in selected[0][0]
    assert selected[0][1] == ["candidate", "base"]
    assert "12.0" in output.read_text(encoding="utf-8")


def test_legacy_xlsx_source_is_opened_read_only(tmp_path: Path, monkeypatch) -> None:
    openpyxl = __import__("openpyxl")
    source, output = tmp_path / "legacy.xlsx", tmp_path / "xlsx.csv"
    workbook = openpyxl.Workbook()
    workbook.active.append(("case_id", "batch", "mean_TTFT"))
    workbook.active.append(("candidate", 1, 8.0))
    workbook.save(source)
    real_load, options = openpyxl.load_workbook, []

    def load(*args, **kwargs):
        options.append(kwargs)
        return real_load(*args, **kwargs)

    monkeypatch.setattr(openpyxl, "load_workbook", load)
    assert (
        main(
            [
                "export",
                "--source",
                "file",
                "--file",
                str(source),
                "--cases",
                "candidate",
                "--metrics",
                "mean_TTFT",
                "--csv-output",
                str(output),
            ]
        )
        == 0
    )

    assert options == [{"read_only": True, "data_only": True}]
    assert "8.0" in output.read_text(encoding="utf-8")


def test_legacy_metric_family_aliases_and_direction_override() -> None:
    views = resolve_metrics(("TTFT", "e2el:P99", "custom"), (), ("custom",))

    assert [view[0] for view in views] == ["mean_TTFT", "P99_E2EL", "custom"]
    assert views[0][2:] == (("ttft", "mean"), "lower")
    assert views[-1][2:] == (("custom",), "lower")


def test_legacy_single_case_uses_default_html_output(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "legacy.csv"
    source.write_text("case_id,batch,mean_TTFT\ncandidate,1,8\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert (
        main(
            [
                "export",
                "--source",
                "file",
                "--file",
                str(source),
                "--cases",
                "candidate",
                "--metrics",
                "TTFT",
                "--offline",
            ]
        )
        == 0
    )

    assert (tmp_path / "perf_report.html").exists()
