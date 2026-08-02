from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.cli.runtime import main
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase


def _run(database: ResultDatabase, run_id: str, engine: str, started_at: str) -> None:
    PersistedFactIngestion(database).begin_run(
        run_id,
        effective_config={
            "target": {"model": "model-a", "protocol": {"kind": "openai-chat"}},
            "dataset": {
                "reader": {"kind": "jsonl"},
                "adapter": {"kind": "openai-messages"},
                "builder": {"kind": "independent-request"},
            },
        },
        manifest={"metadata": {"engine": engine, "gpu": "H20", "gpu_count": 1}},
    )
    with database.connect() as connection:
        connection.execute(
            "UPDATE runs SET status='completed', started_at=?, completed_at=? WHERE run_id=?",
            (started_at, started_at, run_id),
        )


def test_discover_comparisons_generates_executable_canonical_run_plan(
    tmp_path: Path,
    capsys,
) -> None:
    database = ResultDatabase(tmp_path / "results.db")
    _run(database, "focus-old", "candidate", "2026-01-01 00:00:00")
    _run(database, "focus-new", "candidate", "2026-01-03 00:00:00")
    _run(database, "baseline", "baseline", "2026-01-02 00:00:00")
    output = tmp_path / "comparison-plan.json"

    assert (
        main(
            [
                "discover-comparisons",
                "--db",
                str(database.path),
                "--output",
                str(output),
                "--report-dir",
                str(tmp_path / "reports"),
                "--focus-backend",
                "candidate",
                "--baseline-backend",
                "baseline",
            ]
        )
        == 0
    )

    plan = json.loads(output.read_text(encoding="utf-8"))
    assert len(plan["jobs"]) == 1
    argv = plan["jobs"][0]["argv"]
    assert argv[argv.index("--run-ids") + 1] == "focus-new,baseline"
    assert argv[argv.index("--focus-run-id") + 1] == "focus-new"
    assert argv[argv.index("--db") + 1] == str(database.path)
    assert main(["run-plan", "--file", str(output), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "dry_run": True,
        "jobs": [{"index": 0, "command": "export"}],
    }
