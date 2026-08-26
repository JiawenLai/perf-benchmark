from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application.run_control import RunControlState
from perf_benchmark.application.tui_dashboard import (
    TuiRunHost,
    format_observation_line,
    latest_online_observation,
    load_definition_mapping,
)


def _definition(tmp_path: Path) -> Path:
    data = tmp_path / "data.jsonl"
    data.write_text(json.dumps({"question": "hello"}) + "\n", encoding="utf-8")
    path = tmp_path / "case.yaml"
    path.write_text(
        "\n".join(
            (
                "benchmark:",
                f"  fact_store: {{database: {tmp_path / 'results.db'}}}",
                "activations:",
                "  - name: corpus",
                "    plugin: builtin/jsonl-dataset",
                "    config:",
                f"      path: {data}",
                "      profile: openqa",
                f"      work_dir: {tmp_path / 'work'}",
                "  - name: selection",
                "    plugin: builtin/selection",
                "  - name: load",
                "    plugin: builtin/fixed-concurrency",
                "    config: {concurrency: 1, measured_candidates_count: 1}",
                "  - name: api",
                "    plugin: builtin/openai-chat",
                "    config: {base_url: http://127.0.0.1:9, model: model}",
                "",
            )
        ),
        encoding="utf-8",
    )
    return path


def test_load_definition_mapping_resolves_relative_paths(tmp_path: Path) -> None:
    path = _definition(tmp_path)
    loaded = load_definition_mapping(path)
    assert str(loaded["activations"][0]["config"]["path"]).endswith("data.jsonl")


def test_latest_online_observation_reads_trial_diagnostics() -> None:
    snapshot = {
        "trials": [
            {
                "trial_id": "t1",
                "state": "running",
                "diagnostics": [
                    {
                        "online_observation": {
                            "phase": "measured",
                            "in_flight": 2,
                            "client_healthy": True,
                        }
                    }
                ],
            }
        ]
    }
    observation = latest_online_observation(snapshot)
    assert observation is not None
    assert observation["in_flight"] == 2
    assert "inflight=2" in format_observation_line(observation)


@pytest.mark.asyncio
async def test_tui_run_host_create_cancel_and_snapshot_observation(tmp_path: Path) -> None:
    class Supervisor:
        async def start(self, run_id, command, environment):
            return None

        async def cancel(self, run_id):
            return None

        async def wait(self, run_id):
            return 0

    definition = _definition(tmp_path)
    host = TuiRunHost(tmp_path / "state")
    host.manager.supervisor = Supervisor()
    record = await host.start_definition(definition)
    assert record.state in {
        RunControlState.QUEUED,
        RunControlState.RUNNING,
        RunControlState.COMPLETED,
        RunControlState.FAILED,
        RunControlState.CONFIGURATION_FAILED,
        RunControlState.TARGET_FAILED,
        RunControlState.TOOL_CRASHED,
        RunControlState.CANCELLED,
    }
    database = record.database
    database.parent.mkdir(parents=True, exist_ok=True)
    # Seed a running trial observation the same way Load Execution would patch it.
    from perf_benchmark.results.ingestion import PersistedFactIngestion
    from perf_benchmark.results.schema import ResultDatabase
    from result_facts_support import STEADY_POLICY, run_facts, trial_facts

    ingestion = PersistedFactIngestion(ResultDatabase(database))
    ingestion.begin_run(record.run_id, effective_config={}, run_facts=run_facts())
    trial_id = f"{record.run_id}-trial-0001"
    ingestion.begin_trial(
        trial_id,
        record.run_id,
        workload_kind="fixed-concurrency",
        config={"kind": "fixed-concurrency", "concurrency": 1},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="selection-1"),
    )
    import sqlite3

    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE trials SET status='running' WHERE trial_id=?", (trial_id,))
    ingestion.patch_running_trial_diagnostics(
        trial_id,
        {
            "online_observation": {
                "run_id": record.run_id,
                "trial_id": trial_id,
                "phase": "measured",
                "in_flight": 1,
                "max_in_flight": 1,
                "client_healthy": True,
                "failing_checks": [],
                "unavailable": {},
            }
        },
    )
    snapshot = await host.snapshot_active()
    assert snapshot is not None
    observation = latest_online_observation(snapshot)
    assert observation is not None
    assert observation["in_flight"] == 1
    cancelled = await host.cancel_active()
    assert cancelled is not None
