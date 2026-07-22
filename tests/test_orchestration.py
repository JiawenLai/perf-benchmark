from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path

from perf_benchmark.application.orchestration import run_plan


def test_run_plan_dry_run_validates_canonical_export_job_without_side_effects(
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
