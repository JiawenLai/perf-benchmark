from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from pydantic import ValidationError

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    OutputConfig,
    QualityConfig,
    RequestRateConfig,
    SweepConfig,
    TargetConfig,
    TrialMetricCriterionConfig,
)
from perf_benchmark.application.sweep import SweepPlanner
from perf_benchmark.datasets.pipeline.sampling import validate_length_pair_dataset
from perf_benchmark.datasets.pipeline.store import initialize_prepared
from perf_benchmark.engine.load_engine import LoadEngine


def test_reuse_sweep_plans_same_selection_range_for_each_trial() -> None:
    plans = SweepPlanner().plan(
        run_id="run",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 2, 4),
            trial_data_policy="reuse",
            units_per_trial=5,
        ),
        selected_count=20,
    )

    assert [plan.trial_id for plan in plans] == [
        "run-trial-0001",
        "run-trial-0002",
        "run-trial-0003",
    ]
    assert [plan.workload.concurrency for plan in plans] == [1, 2, 4]
    assert [(plan.rank_start, plan.rank_count) for plan in plans] == [
        (0, 5),
        (0, 5),
        (0, 5),
    ]


def test_disjoint_sweep_plans_non_overlapping_ranges() -> None:
    plans = SweepPlanner().plan(
        run_id="run",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(2, 4, 8),
            trial_data_policy="disjoint",
            units_per_trial=4,
        ),
        selected_count=12,
    )

    assert [(plan.rank_start, plan.rank_count) for plan in plans] == [
        (0, 4),
        (4, 4),
        (8, 4),
    ]


def test_disjoint_sweep_supports_different_units_for_each_concurrency() -> None:
    plans = SweepPlanner().plan(
        run_id="run",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 2, 4, 8, 16),
            trial_data_policy="disjoint",
            units_per_trial=(10, 20, 40, 80, 160),
        ),
        selected_count=310,
    )

    assert [plan.workload.concurrency for plan in plans] == [1, 2, 4, 8, 16]
    assert [(plan.rank_start, plan.rank_count) for plan in plans] == [
        (0, 10),
        (10, 20),
        (30, 40),
        (70, 80),
        (150, 160),
    ]


def test_reuse_sweep_with_different_units_uses_nested_prefixes() -> None:
    plans = SweepPlanner().plan(
        run_id="run",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 2, 4),
            trial_data_policy="reuse",
            units_per_trial=(10, 20, 40),
        ),
        selected_count=40,
    )

    assert [(plan.rank_start, plan.rank_count) for plan in plans] == [
        (0, 10),
        (0, 20),
        (0, 40),
    ]


def test_length_pair_sweep_keeps_each_pair_in_its_own_trial_range() -> None:
    plans = SweepPlanner().plan(
        run_id="run",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 2),
            trial_data_policy="reuse",
            units_per_trial=3,
            length_pairs=((128, 32), (256, 64)),
        ),
        selected_count={(128, 32): 3, (256, 64): 3},
    )

    assert [plan.length_pair for plan in plans] == [(128, 32), (128, 32), (256, 64), (256, 64)]
    assert [plan.workload.concurrency for plan in plans] == [1, 2, 1, 2]


def test_sweep_rejects_insufficient_selection_and_non_fixed_workload() -> None:
    with pytest.raises(ValueError, match="12 selected units"):
        SweepPlanner().plan(
            run_id="run",
            workload=FixedConcurrencyConfig(concurrency=1),
            sweep=SweepConfig(
                concurrencies=(1, 2, 3),
                trial_data_policy="disjoint",
                units_per_trial=5,
            ),
            selected_count=12,
        )

    with pytest.raises(ValidationError, match="fixed-concurrency"):
        EffectiveConfig.model_validate(
            {
                "target": {"base_url": "http://localhost", "model": "m"},
                "dataset": {
                    "path": "data.jsonl",
                    "work_dir": "work",
                },
                "workload": RequestRateConfig(
                    request_rate=1,
                    max_in_flight_requests=1,
                ).model_dump(),
                "sweep": {
                    "concurrencies": [1, 2],
                    "trial_data_policy": "reuse",
                    "units_per_trial": 1,
                },
                "output": {"result_db": "results.db"},
            }
        )


def test_auto_tune_supports_disjoint_variable_units_and_requires_multiple_seeds() -> None:
    disjoint = SweepConfig(
        concurrencies=(1, 2, 4, 8, 16),
        trial_data_policy="disjoint",
        units_per_trial=(10, 20, 40, 80, 160),
        auto_tune=True,
    )
    assert disjoint.units_for_concurrency(10) == 100
    assert disjoint.required_selection_units == 720
    with pytest.raises(ValidationError, match="seed points"):
        SweepConfig(
            concurrencies=(1,),
            trial_data_policy="reuse",
            units_per_trial=10,
            auto_tune=True,
        )
    adaptive = SweepConfig(
        concurrencies=(1, 2, 4, 8, 16),
        trial_data_policy="reuse",
        units_per_trial=(10, 20, 40, 80, 160),
        auto_tune=True,
    )
    assert adaptive.units_for_concurrency(10) == 100


def test_units_per_trial_list_must_match_concurrency_count() -> None:
    with pytest.raises(ValidationError, match="one value per concurrency"):
        SweepConfig(
            concurrencies=(1, 2, 4),
            trial_data_policy="disjoint",
            units_per_trial=(10, 20),
        )


def test_length_pair_preflight_reports_token_coverage_and_available_pairs(
    tmp_path: Path,
) -> None:
    prepared = tmp_path / "prepared.db"
    with sqlite3.connect(prepared) as connection:
        initialize_prepared(connection, memory_budget_mb=16)
        connection.executemany(
            """
            INSERT INTO workload_units(
              source_rank, unit_id, kind, input_tokens, output_tokens, metadata_json
            ) VALUES (?, ?, 'request', ?, ?, '{}')
            """,
            [
                (0, "a", 512, 128),
                (1, "b", 512, 128),
                (2, "c", 2048, 256),
                (3, "missing", None, None),
            ],
        )

    with pytest.raises(ValueError) as captured:
        validate_length_pair_dataset(
            prepared_store_uri=str(prepared),
            sweep=SweepConfig(
                concurrencies=(1, 2),
                trial_data_policy="reuse",
                units_per_trial=2,
                length_pairs=((512, 128), (2048, 256)),
            ),
            sampling_selector="all",
            sampling_count=None,
        )

    message = str(captured.value)
    assert "before any trial started" in message
    assert "[2048, 256]: found 1, need at least 2" in message
    assert "total=4, input=3, output=3, both=3" in message
    assert "[512, 128] x 2" in message
    assert "does not resize requests" in message


def test_length_pair_sampling_count_is_checked_during_config_validation(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValidationError, match="sampling.count=3"):
        EffectiveConfig.model_validate(
            {
                "target": {"base_url": "http://localhost", "model": "m"},
                "dataset": {"path": str(tmp_path / "data.jsonl"), "work_dir": "work"},
                "sampling": {"selector": "first", "count": 3},
                "workload": {"kind": "fixed-concurrency", "concurrency": 1},
                "sweep": {
                    "concurrencies": [1, 2],
                    "trial_data_policy": "disjoint",
                    "units_per_trial": [2, 2],
                    "length_pairs": [[512, 128]],
                },
                "output": {"result_db": "results.db"},
            }
        )


def test_auto_tune_disjoint_count_is_checked_during_config_validation(tmp_path: Path) -> None:
    config = {
        "target": {"base_url": "http://localhost", "model": "m"},
        "dataset": {"path": str(tmp_path / "data.jsonl"), "work_dir": "work"},
        "sampling": {"selector": "first", "count": 719},
        "workload": {"kind": "fixed-concurrency", "concurrency": 1},
        "sweep": {
            "concurrencies": [1, 2, 4, 8, 16],
            "trial_data_policy": "disjoint",
            "units_per_trial": [10, 20, 40, 80, 160],
            "auto_tune": True,
        },
        "quality": {
            "capacity": [{"metric": "ttft_p95", "operator": "<=", "threshold": 3000}]
        },
        "output": {"result_db": "results.db"},
    }
    with pytest.raises(ValidationError, match=r"sampling\.count >= 720"):
        EffectiveConfig.model_validate(config)
    config["sampling"]["count"] = 720
    assert EffectiveConfig.model_validate(config).sweep.required_selection_units == 720


@asynccontextmanager
async def _chat_server(calls: list[str]):
    async def handler(request: web.Request):
        body = await request.json()
        calls.append(body["messages"][-1]["content"])
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_application_runs_sweep_from_one_prepared_selection(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(6)
        ],
    )
    calls: list[str] = []
    result_db = tmp_path / "results.db"
    work_dir = tmp_path / "work"
    policies = []
    run_trial = LoadEngine.run_trial

    async def record_run_trial(self, trial):
        policies.append(trial.policy)
        return await run_trial(self, trial)

    monkeypatch.setattr(LoadEngine, "run_trial", record_run_trial)
    async with _chat_server(calls) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(path=source, work_dir=work_dir),
                workload=FixedConcurrencyConfig(concurrency=1),
                sweep=SweepConfig(
                    concurrencies=(1, 2),
                    trial_data_policy="reuse",
                    units_per_trial=3,
                ),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    assert len(result.trials) == 2
    assert len(policies) == 2
    assert policies[0] is not policies[1]
    assert policies[0].policy_hash != policies[1].policy_hash
    assert [trial.summary.total for trial in result.trials] == [3, 3]
    assert sorted(calls) == ["0", "0", "1", "1", "2", "2"]
    assert len(list(work_dir.glob("prepared-*.db"))) == 1
    with sqlite3.connect(result_db) as connection:
        rows = connection.execute(
            "SELECT trial_id, workload_config_json FROM trials ORDER BY trial_id"
        ).fetchall()
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
    assert [row[0] for row in rows] == [
        f"{result.run_id}-trial-0001",
        f"{result.run_id}-trial-0002",
    ]
    assert ['"concurrency":1' in rows[0][1], '"concurrency":2' in rows[1][1]] == [
        True,
        True,
    ]
    measured = [manifest["scheduling"][trial.trial_id]["measured"] for trial in result.trials]
    assert [item["scheduling_policy_hash"] for item in measured] == [
        policy.policy_hash for policy in policies
    ]


@pytest.mark.asyncio
async def test_application_runs_variable_disjoint_trials_without_reusing_units(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "disjoint-requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(3)
        ],
    )
    calls: list[str] = []
    async with _chat_server(calls) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(path=source, work_dir=tmp_path / "work"),
                workload=FixedConcurrencyConfig(concurrency=1),
                sweep=SweepConfig(
                    concurrencies=(1, 2),
                    trial_data_policy="disjoint",
                    units_per_trial=(1, 2),
                ),
                output=OutputConfig(result_db=tmp_path / "results.db", console=False),
            )
        )

    assert [trial.summary.total for trial in result.trials] == [1, 2]
    assert sorted(calls) == ["0", "1", "2"]


@pytest.mark.asyncio
async def test_application_auto_tuner_stops_after_first_unsatisfied_seed(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "tuning.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(2)
        ],
    )
    calls: list[str] = []
    result_db = tmp_path / "tuning.db"
    async with _chat_server(calls) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(path=source, work_dir=tmp_path / "tuning-work"),
                workload=FixedConcurrencyConfig(concurrency=1),
                sweep=SweepConfig(
                    concurrencies=(1, 2, 4),
                    trial_data_policy="reuse",
                    units_per_trial=2,
                    auto_tune=True,
                ),
                quality=QualityConfig(
                    capacity=(
                        TrialMetricCriterionConfig(
                            metric="request_throughput", operator="<", threshold=0
                        ),
                    )
                ),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    assert len(result.trials) == 1
    assert result.capacity_search.maximum_acceptable_concurrency is None
    assert result.capacity_search.tested == ((1, False),)
    with sqlite3.connect(result_db) as connection:
        configs = [
            __import__("json").loads(row[0])
            for row in connection.execute("SELECT workload_config_json FROM trials")
        ]
    assert [item["concurrency"] for item in configs] == [1]
