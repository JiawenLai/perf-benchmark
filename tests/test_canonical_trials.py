from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from pydantic import ValidationError

import perf_benchmark.application as application_module
from perf_benchmark.application import run_benchmark
from perf_benchmark.application.preparation_execution import PreparationFailed
from perf_benchmark.application.selection_assembly import configured_selection_bindings
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    ResultsConfig,
    SelectionConfigModel,
    TargetConfig,
    load_effective_config,
)


def _base_config(tmp_path: Path, source: Path, **updates) -> dict[str, object]:
    values: dict[str, object] = {
        "seed": 17,
        "target": TargetConfig(base_url="http://unused", model="m"),
        "dataset": DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        "trials": ClosedLoopTrialsConfig(
            concurrencies=1,
            measured_candidates_count=1,
        ),
        "warmup": DisabledWarmupPluginConfig(),
        "results": ResultsConfig(database=tmp_path / "results.db", reporters=()),
    }
    values.update(updates)
    return values


def test_closed_loop_trials_normalize_canonical_defaults() -> None:
    scalar = ClosedLoopTrialsConfig(
        concurrencies=8,
        measured_candidates_count="x10",
        max_duration="1m",
    )
    listed = ClosedLoopTrialsConfig(
        concurrencies=[8],
        measured_candidates_count="x10",
        max_duration="60s",
    )

    assert scalar.concurrencies == listed.concurrencies == (8,)
    assert scalar.repetitions == 1
    assert scalar.measured_candidates_count.multiplier == 10
    assert scalar.max_duration_seconds == listed.max_duration_seconds == 60
    assert scalar.allocation.model_dump() == {
        "points": "reuse",
        "repetitions": "disjoint",
        "on_exhaustion": "cycle",
    }

    assert ClosedLoopTrialsConfig(
        concurrencies=[8, 2, 5], measured_candidates_count=1
    ).concurrencies == (8, 2, 5)


@pytest.mark.parametrize(
    "trials",
    [
        {"kind": "single", "concurrencies": 1, "measured_candidates_count": 1},
        {"kind": "sweep", "concurrencies": [1, 2], "measured_candidates_count": 1},
        {
            "kind": "closed-loop",
            "concurrencies": 1,
            "measured_candidates_count": 1,
            "mode": "fixed",
        },
        {
            "kind": "closed-loop",
            "concurrencies": 1,
            "measured_candidates_count": 1,
            "duration": "1m",
        },
        {
            "kind": "closed-loop",
            "concurrencies": 1,
            "measured_candidates_count": 1,
            "duration_s": 60,
        },
        {
            "kind": "closed-loop",
            "concurrencies": 1,
            "measured_candidates_count": 1,
            "min_valid_repetitions": 1,
        },
        {
            "kind": "closed-loop",
            "concurrencies": 1,
            "measured_candidates_count": 1,
            "repetition_allocation": "same_selection",
        },
    ],
)
def test_canonical_trials_reject_retired_trial_fields(tmp_path, write_jsonl, trials) -> None:
    source = write_jsonl("retired.jsonl", [])
    with pytest.raises(ValidationError):
        EffectiveConfig.model_validate(_base_config(tmp_path, source, trials=trials))


@pytest.mark.parametrize("retired", ["workload", "traffic"])
def test_effective_config_rejects_retired_scheduling_tables(
    tmp_path: Path, write_jsonl, retired: str
) -> None:
    source = write_jsonl("retired-table.jsonl", [])
    values = _base_config(tmp_path, source)
    values[retired] = {"kind": "fixed-concurrency", "concurrency": 1}

    with pytest.raises(ValidationError, match=rf"\b{retired}\b.*retired.*trials"):
        EffectiveConfig.model_validate(values)


def test_toml_loads_only_canonical_trials(tmp_path: Path, write_jsonl) -> None:
    source = write_jsonl("canonical.jsonl", [])
    config_path = tmp_path / "case.toml"
    config_path.write_text(
        f"""
seed = 42

[target]
base_url = "http://unused"
model = "m"

[dataset]
path = {str(source)!r}
profile = "openai-messages"
work_dir = "work"

[trials]
kind = "closed-loop"
concurrencies = 2
measured_candidates_count = "x3"
max_duration = "500ms"

[results]
database = "results.db"
reporters = []
""",
        encoding="utf-8",
    )

    config = load_effective_config(config_path)

    assert config.seed == 42
    assert config.trials.concurrencies == (2,)
    assert config.trials.measured_candidates_count.multiplier == 3
    assert config.trials.max_duration_seconds == 0.5
    assert "workload" not in config.model_dump(mode="json")


def test_global_seed_overrides_random_selection_component_seeds() -> None:
    selection = SelectionConfigModel.model_validate(
        {
            "selectors": [{"kind": "stable-random", "seed": 999}],
            "orderer": {"kind": "stable-random", "seed": 999},
        }
    )

    binding = configured_selection_bindings(selection, seed=17)[0]

    assert binding.config["selectors"][0]["seed"] == 17
    assert binding.config["orderer"]["seed"] == 17


@asynccontextmanager
async def _chat_server():
    calls = 0

    async def handler(_request: web.Request):
        nonlocal calls
        calls += 1
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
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
        yield f"http://127.0.0.1:{port}", lambda: calls
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_minimal_closed_loop_runs_all_three_stages_and_persists_facts(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [
            {
                "id": "one",
                "token_name": "one",
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "messages": [{"role": "user", "content": "hello"}],
            }
        ],
    )
    async with _chat_server() as (base_url, calls):
        config = EffectiveConfig.model_validate(
            _base_config(
                tmp_path,
                source,
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
            )
        )
        result = await run_benchmark(config)

    assert calls() == 1
    assert result.summary.total == result.summary.succeeded == 1
    assert result.preparation_execution.execution_id
    assert result.result_projection is not None
    with sqlite3.connect(config.results.database) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "completed"
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "completed"
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_closed_loop_points_are_point_major_and_repetition_complete(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "points.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(4)
        ],
    )
    async with _chat_server() as (base_url, calls):
        config = EffectiveConfig.model_validate(
            _base_config(
                tmp_path,
                source,
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                trials={
                    "kind": "closed-loop",
                    "concurrencies": [1, 2],
                    "repetitions": 2,
                    "measured_candidates_count": 1,
                },
            )
        )
        result = await run_benchmark(config)

    assert calls() == 4
    assert [trial.trial_id for trial in result.trials] == [
        f"{result.run_id}-point-0001-rep-001",
        f"{result.run_id}-point-0001-rep-002",
        f"{result.run_id}-point-0002-rep-001",
        f"{result.run_id}-point-0002-rep-002",
    ]
    with sqlite3.connect(result.result_projection.location) as connection:
        qualification = connection.execute(
            "SELECT scope_id, metric, value FROM metric_points "
            "WHERE scope='sweep-point' AND metric LIKE 'repetition_%' "
            "ORDER BY scope_id, metric"
        ).fetchall()
        unavailable_throughput = connection.execute(
            "SELECT COUNT(*) FROM metric_points WHERE scope='sweep-point' "
            "AND metric='request_throughput' AND statistic='value_median' "
            "AND availability='unavailable' AND valid_sample_count=0 "
            "AND expected_sample_count=2 AND missing_sample_count=2"
        ).fetchone()[0]

    assert qualification == [
        (f"{result.run_id}-point-0001", "repetition_expected", 2.0),
        (f"{result.run_id}-point-0001", "repetition_failed", 2.0),
        (f"{result.run_id}-point-0001", "repetition_qualified", 0.0),
        (f"{result.run_id}-point-0001", "repetition_valid", 0.0),
        (f"{result.run_id}-point-0002", "repetition_expected", 2.0),
        (f"{result.run_id}-point-0002", "repetition_failed", 2.0),
        (f"{result.run_id}-point-0002", "repetition_qualified", 0.0),
        (f"{result.run_id}-point-0002", "repetition_valid", 0.0),
    ]
    assert unavailable_throughput == 2


@pytest.mark.asyncio
async def test_candidate_shortfall_fails_before_target_io(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "shortfall.jsonl",
        [
            {
                "id": "one",
                "token_name": "one",
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "messages": [{"role": "user", "content": "hello"}],
            }
        ],
    )
    preflight_calls = 0

    async def preflight(*_args, **_kwargs):
        nonlocal preflight_calls
        preflight_calls += 1
        return "m"

    monkeypatch.setattr(application_module, "preflight_model", preflight)
    config = EffectiveConfig.model_validate(
        _base_config(
            tmp_path,
            source,
            trials={
                "kind": "closed-loop",
                "concurrencies": 1,
                "measured_candidates_count": 2,
                "allocation": {"on_exhaustion": "fail"},
            },
        )
    )

    with pytest.raises(PreparationFailed, match="workload preparation failed") as caught:
        await run_benchmark(config)

    assert caught.value.__cause__ is None
    assert "secret" not in str(caught.value).lower()
    assert preflight_calls == 0
