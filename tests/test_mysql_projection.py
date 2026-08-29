from __future__ import annotations

import json

from perf_benchmark.plugins.delivery.mysql_result_sink.sink import write_canonical_projection


class _Cursor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...] | None]] = []

    def execute(self, statement: str, parameters=()) -> None:
        self.calls.append((statement, tuple(parameters) if parameters else None))


def test_mysql_projection_persists_dedicated_run_and_trial_facts() -> None:
    cursor = _Cursor()
    write_canonical_projection(
        cursor,
        {
            "run": {
                "run_id": "run-1",
                "status": "completed",
                "effective_config": {"target": {"model": "model-1"}},
            },
            "run_facts": {"artifacts": [{"kind": "prepared-dataset", "identity": "d1"}]},
            "trials": [
                {
                    "trial_id": "trial-1",
                    "run_id": "run-1",
                    "status": "completed",
                    "workload_kind": "fixed-concurrency",
                    "workload_config": {"concurrency": 2},
                    "selection": {"allocation_hash": "allocation-1"},
                    "scheduling": [{"execution": "measured", "policy_hash": "policy-1"}],
                    "summary": {"request_throughput": 4.0},
                    "diagnostics": {"status": "ok"},
                }
            ],
        },
    )

    statements = "\n".join(statement for statement, _ in cursor.calls)
    assert "manifest" not in statements.lower()
    run_insert = next(
        parameters
        for statement, parameters in cursor.calls
        if "INSERT INTO benchmark_runs" in statement
    )
    assert run_insert is not None
    assert json.loads(run_insert[2]) == {"target": {"model": "model-1"}}
    assert json.loads(run_insert[3]) == {
        "artifacts": [{"kind": "prepared-dataset", "identity": "d1"}]
    }
    trial_insert = next(
        parameters
        for statement, parameters in cursor.calls
        if "INSERT INTO benchmark_trials" in statement
    )
    assert trial_insert is not None
    assert json.loads(trial_insert[5]) == {"allocation_hash": "allocation-1"}
    assert json.loads(trial_insert[6]) == [
        {"execution": "measured", "policy_hash": "policy-1"}
    ]
