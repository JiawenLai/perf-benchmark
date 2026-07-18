from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from perf_benchmark.config.compatibility import verify_legacy_fixture
from perf_benchmark.results.schema import initialize_schema


TRANSLATED_MODES = (
    ("dynamic-fixed", "fixed-concurrency"),
    ("dynamic-rps", "request-rate"),
    ("dynamic-replay", "historical-replay"),
    ("per-user-replay", "fixed-active-sessions"),
    ("multi-turn", "legacy-client-lanes"),
)


def _write_result_database(path: Path, workload_kind: str, *, fail=False) -> None:
    summary = {
        "total": 2,
        "succeeded": 1 if fail else 2,
        "failed": 1 if fail else 0,
        "avg_prompt_tokens": 3.5,
        "avg_completion_tokens": 1.5,
    }
    with sqlite3.connect(path) as connection:
        initialize_schema(connection)
        connection.execute(
            "INSERT INTO runs(run_id, status, effective_config_json, manifest_json) "
            "VALUES ('run', 'completed', '{}', '{}')"
        )
        connection.execute(
            "INSERT INTO trials(trial_id, run_id, status, workload_kind, "
            "workload_config_json, summary_json) VALUES (?, 'run', 'completed', ?, '{}', ?)",
            ("trial", workload_kind, json.dumps(summary)),
        )
        for index, source_id in enumerate(("request-a", "request-b")):
            failed = fail and index == 1
            connection.execute(
                "INSERT INTO request_results(request_id, attempt_id, trial_id, "
                "source_request_id, outcome, scheduled_ns, started_ns, completed_ns, "
                "token_offsets_json, prompt_tokens, completion_tokens, error_code) "
                "VALUES (?, ?, 'trial', ?, ?, ?, ?, ?, '[]', ?, ?, ?)",
                (
                    f"id-{index}",
                    f"attempt-{index}",
                    source_id,
                    "client_error" if failed else "success",
                    index,
                    index,
                    index + 1,
                    3 + index,
                    1 + index,
                    "forced" if failed else None,
                ),
            )


def _write_legacy_fixture(path: Path, mode: str, workload_kind: str) -> None:
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "legacy_mode": mode,
                "workload_kind": workload_kind,
                "requests": [
                    {
                        "source_request_id": "request-a",
                        "outcome": "success",
                        "prompt_tokens": 3,
                        "completion_tokens": 1,
                        "error_code": None,
                    },
                    {
                        "source_request_id": "request-b",
                        "outcome": "success",
                        "prompt_tokens": 4,
                        "completion_tokens": 2,
                        "error_code": None,
                    },
                ],
                "summary": {
                    "total": 2,
                    "succeeded": 2,
                    "failed": 0,
                    "avg_prompt_tokens": 3.5,
                    "avg_completion_tokens": 1.5,
                },
            }
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(("mode", "workload_kind"), TRANSLATED_MODES)
def test_translated_modes_match_legacy_terminal_fixtures(
    tmp_path: Path,
    mode: str,
    workload_kind: str,
) -> None:
    database = tmp_path / f"{mode}.db"
    fixture = tmp_path / f"{mode}.json"
    _write_result_database(database, workload_kind)
    _write_legacy_fixture(fixture, mode, workload_kind)

    comparison = verify_legacy_fixture(fixture, database, "trial")

    assert comparison.matched is True
    assert comparison.compared_requests == 2
    assert comparison.mismatches == ()


def test_fixture_comparison_reports_bounded_actionable_differences(
    tmp_path: Path,
) -> None:
    database = tmp_path / "failed.db"
    fixture = tmp_path / "expected.json"
    _write_result_database(database, "request-rate", fail=True)
    _write_legacy_fixture(fixture, "dynamic-rps", "request-rate")

    comparison = verify_legacy_fixture(
        fixture,
        database,
        "trial",
        max_mismatches=2,
    )

    assert comparison.matched is False
    assert len(comparison.mismatches) == 2
    assert any("request-b.outcome" in item for item in comparison.mismatches)
    assert any("summary.succeeded" in item for item in comparison.mismatches)
