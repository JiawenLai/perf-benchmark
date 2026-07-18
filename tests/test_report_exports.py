from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

from perf_benchmark.cli import main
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
        "source_request_id",
        "session_id",
        "turn_id",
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

    report = service._load_trial("trial")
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
    csv_output = service.export_comparison(
        ("run", "candidate"), "csv", tmp_path / "comparison.csv"
    )
    html_output = service.export_comparison(
        ("run", "candidate"), "html", tmp_path / "comparison.html"
    )

    assert report.run_ids == ("run", "candidate")
    assert len(report.rows) == 2
    concurrency_two = next(
        row for row in report.rows if row.workload_config["concurrency"] == 2
    )
    assert [cell.trial_id if cell else None for cell in concurrency_two.cells] == [
        "trial",
        "candidate-2",
    ]
    concurrency_four = next(
        row for row in report.rows if row.workload_config["concurrency"] == 4
    )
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

    assert main(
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
    ) == 0
    assert "candidate-trial" in output.read_text(encoding="utf-8")
