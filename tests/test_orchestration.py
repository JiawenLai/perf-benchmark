from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path

import pytest

from perf_benchmark.orchestration import discover_comparison_plan, run_plan


def test_run_plan_dry_run_validates_export_jobs_without_side_effects(
    tmp_path: Path, capsys
) -> None:
    plan = tmp_path / "plan.json"
    output = tmp_path / "report.html"
    plan.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "command": "export",
                        "argv": [
                            "--db",
                            str(tmp_path / "missing.db"),
                            "--run-ids",
                            "one,two",
                            "--format",
                            "html",
                            "--output",
                            str(output),
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    assert run_plan(Namespace(file=str(plan), dry_run=True)) == 0
    assert not output.exists()
    assert '"dry_run": true' in capsys.readouterr().out


def test_discover_comparisons_streams_latest_pairs_without_credentials(
    tmp_path: Path, monkeypatch
) -> None:
    batches = [
        [
            {
                "case_id": "focus-old",
                "backend": "candidate",
                "model": "model-a",
                "gpu": "gpu-a",
                "mode": "online",
                "dataset_type": "openqa",
                "other_params": '{"inference_mode":"vllm"}',
                "created_at": "2026-01-01 00:00:00",
            },
            {
                "case_id": "baseline-new",
                "backend": "baseline",
                "model": "model-a",
                "gpu": "gpu-a",
                "mode": "online",
                "dataset_type": "openqa",
                "other_params": '{"inference_mode":"customized"}',
                "created_at": "2026-01-03 00:00:00",
            },
        ],
        [
            {
                "case_id": "focus-new",
                "backend": "candidate",
                "model": "model-a",
                "gpu": "gpu-a",
                "mode": "online",
                "dataset_type": "openqa",
                "other_params": '{"inference_mode":"vllm"}',
                "created_at": "2026-01-02 00:00:00",
            },
            {
                "case_id": "baseline-old",
                "backend": "baseline",
                "model": "model-a",
                "gpu": "gpu-a",
                "mode": "online",
                "dataset_type": "openqa",
                "other_params": '{"inference_mode":"customized"}',
                "created_at": "2026-01-01 00:00:00",
            },
        ],
    ]
    connected = {}

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            pass

        def execute(self, statement, parameters) -> None:
            connected["query"] = (statement, parameters)

        def fetchmany(self, size):
            connected.setdefault("fetch_sizes", []).append(size)
            return batches.pop(0) if batches else []

    class Remote:
        def cursor(self):
            return Cursor()

        def close(self) -> None:
            connected["closed"] = True

    class Driver:
        class cursors:
            DictCursor = object()

        @staticmethod
        def connect(**kwargs):
            connected.update(kwargs)
            return Remote()

    monkeypatch.setenv("PERF_MYSQL_PASSWORD", "secret-value")
    output = tmp_path / "plan.json"

    assert (
        discover_comparison_plan(
            output, tmp_path / "reports", "candidate", "baseline", lambda: Driver
        )
        == 1
    )

    plan_text = output.read_text(encoding="utf-8")
    plan = json.loads(plan_text)
    argv = plan["jobs"][0]["argv"]
    assert argv[argv.index("--cases") + 1 : argv.index("--focus")] == [
        "focus-new",
        "baseline-new",
    ]
    assert "secret-value" not in plan_text
    assert connected["password"] == "secret-value"
    assert connected["fetch_sizes"] == [1000, 1000, 1000]
    assert connected["closed"] is True
    assert not list(tmp_path.glob(".comparison-*.db"))


def test_discover_comparisons_cleans_temporary_database_on_connect_failure(
    tmp_path: Path,
) -> None:
    class Driver:
        class cursors:
            DictCursor = object()

        @staticmethod
        def connect(**_kwargs):
            raise RuntimeError("unavailable")

    with pytest.raises(RuntimeError, match="unavailable"):
        discover_comparison_plan(
            tmp_path / "plan.json", tmp_path / "reports", "candidate", "baseline", lambda: Driver
        )
    assert not list(tmp_path.glob(".comparison-*.db"))
