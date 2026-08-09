from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from pydantic import ValidationError

import perf_benchmark.application as application_module
from perf_benchmark.application import run_benchmark
from perf_benchmark.datasets.preparation.executions import PreparationFailed
from perf_benchmark.application.selection_assembly import configured_selection_bindings
from perf_benchmark.application.trial_assembly import canonical_execution_workload
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    HistoricalTrialsConfig,
    OpenLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
    load_effective_config,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.scheduling.models import HistoricalReplayConfig, RequestRateConfig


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


def test_open_loop_and_historical_use_one_safety_cap() -> None:
    open_loop = OpenLoopTrialsConfig(
        concurrencies=8,
        request_rate=20,
        measured_candidates_count=12,
    )
    historical = HistoricalTrialsConfig(
        concurrencies=4,
        time_scale=2,
        measured_candidates_count=12,
    )

    assert open_loop.concurrencies == (8,)
    assert historical.concurrencies == (4,)
    assert OpenLoopTrialsConfig(
        concurrencies=[8],
        request_rate=20,
        measured_candidates_count=12,
    ).concurrencies == (8,)
    assert HistoricalTrialsConfig(
        concurrencies=[4],
        measured_candidates_count=12,
    ).concurrencies == (4,)


@pytest.mark.parametrize(
    "trials",
    [
        {
            "kind": "open-loop",
            "concurrencies": "unlimited",
            "request_rate": 20,
            "measured_candidates_count": "x10",
        },
        {
            "kind": "historical",
            "concurrencies": "unlimited",
            "measured_candidates_count": "x10",
        },
        {
            "kind": "open-loop",
            "concurrencies": 8,
            "request_rate": float("inf"),
            "measured_candidates_count": 12,
        },
    ],
)
def test_arrival_driven_trials_reject_ambiguous_or_unbounded_inputs(trials) -> None:
    with pytest.raises(ValidationError):
        (
            OpenLoopTrialsConfig.model_validate(trials)
            if trials["kind"] == "open-loop"
            else HistoricalTrialsConfig.model_validate(trials)
        )


@pytest.mark.parametrize("kind", ["open-loop", "historical"])
def test_unlimited_rejects_slo_before_runtime(kind: str) -> None:
    trials = {
        "kind": kind,
        "concurrencies": "unlimited",
        "measured_candidates_count": 4,
        "slo": {"method": "interpolated"},
    }
    if kind == "open-loop":
        trials["request_rate"] = 20

    model = OpenLoopTrialsConfig if kind == "open-loop" else HistoricalTrialsConfig
    with pytest.raises(ValidationError, match="unlimited.*cannot use SLO"):
        model.model_validate(trials)


@pytest.mark.parametrize(
    ("trials", "expected_type", "expected_cap"),
    [
        (
            {
                "kind": "open-loop",
                "concurrencies": 3,
                "request_rate": 20,
                "measured_candidates_count": 12,
            },
            RequestRateConfig,
            3,
        ),
        (
            {
                "kind": "historical",
                "concurrencies": 5,
                "time_scale": 2,
                "measured_candidates_count": 12,
            },
            HistoricalReplayConfig,
            5,
        ),
    ],
)
def test_arrival_driven_trials_build_their_frozen_scheduling_workload(
    tmp_path: Path, write_jsonl, trials, expected_type, expected_cap
) -> None:
    source = write_jsonl("arrival-driven.jsonl", [])
    config = EffectiveConfig.model_validate(_base_config(tmp_path, source, trials=trials))

    workload = canonical_execution_workload(config)

    assert isinstance(workload, expected_type)
    assert workload.max_in_flight_requests == expected_cap


@pytest.mark.parametrize("kind", ["open-loop", "historical"])
def test_unlimited_remains_explicit_until_trial_allocation(
    tmp_path: Path,
    write_jsonl,
    kind: str,
) -> None:
    source = write_jsonl("unlimited-intent.jsonl", [])
    trials = {
        "kind": kind,
        "concurrencies": "unlimited",
        "measured_candidates_count": 4,
    }
    if kind == "open-loop":
        trials["request_rate"] = 20
    config = EffectiveConfig.model_validate(_base_config(tmp_path, source, trials=trials))

    workload = canonical_execution_workload(config)

    assert workload.max_in_flight_requests == "unlimited"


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


@asynccontextmanager
async def _delayed_chat_server(delay_s: float):
    calls = 0
    active = 0
    max_active = 0
    starts: list[float] = []

    async def handler(_request: web.Request):
        nonlocal active, calls, max_active
        calls += 1
        active += 1
        max_active = max(max_active, active)
        starts.append(asyncio.get_running_loop().time())
        try:
            await asyncio.sleep(delay_s)
            return web.json_response(
                {
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                }
            )
        finally:
            active -= 1

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", lambda: (calls, max_active, tuple(starts))
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "extra", "workload_kind"),
    [
        (
            "open-loop",
            {"request_rate": 25, "arrival": "deterministic", "concurrencies": 2},
            "request-rate",
        ),
        (
            "historical",
            {"time_scale": 1, "concurrencies": 2},
            "historical-replay",
        ),
    ],
)
async def test_arrival_driven_trials_cap_target_and_persist_arrival_facts(
    tmp_path: Path,
    write_jsonl,
    kind: str,
    extra: dict[str, object],
    workload_kind: str,
) -> None:
    source = write_jsonl(
        f"{kind}.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": f"2024-01-01T00:00:00.{index * 40_000:06d}+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(4)
        ],
    )
    async with _delayed_chat_server(0.08) as (base_url, stats):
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
                    "kind": kind,
                    "measured_candidates_count": 4,
                    **extra,
                },
            )
        )
        result = await run_benchmark(config)

    calls, max_active, starts = stats()
    assert calls == 4
    assert max_active <= 2
    assert len(starts) == calls
    assert starts[-1] - starts[0] >= 0.06
    if kind == "historical":
        assert all(0.02 <= gap <= 0.07 for gap in (b - a for a, b in zip(starts, starts[1:])))
    assert result.summary.total == result.summary.succeeded == calls
    with sqlite3.connect(result.result_db) as connection:
        trial = connection.execute(
            "SELECT workload_kind, workload_config_json FROM trials WHERE run_id=?",
            (result.run_id,),
        ).fetchone()
        assert trial is not None
        assert trial[0] == workload_kind
        assert '"max_in_flight_requests":2' in trial[1]
        request_count = connection.execute(
            "SELECT COUNT(*) FROM request_results WHERE trial_id IN "
            "(SELECT trial_id FROM trials WHERE run_id=?)",
            (result.run_id,),
        ).fetchone()[0]
        assert request_count == calls
        if kind == "open-loop":
            unmet = connection.execute(
                "SELECT COUNT(*) FROM arrival_facts WHERE trial_id IN "
                "(SELECT trial_id FROM trials WHERE run_id=?) AND reason='max_in_flight'",
                (result.run_id,),
            ).fetchone()[0]
            assert unmet > 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "extra"),
    [
        (
            "open-loop",
            {"request_rate": 500, "arrival": "deterministic", "concurrencies": 2},
        ),
        ("historical", {"time_scale": 1, "concurrencies": 2}),
    ],
)
async def test_arrival_driven_cycle_reuses_a_short_frozen_pool(
    tmp_path: Path,
    write_jsonl,
    kind: str,
    extra: dict[str, object],
) -> None:
    source = write_jsonl(
        f"{kind}-cycle.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": f"2024-01-01T00:00:00.{index * 40_000:06d}+00:00"
                if kind == "historical"
                else "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(2)
        ],
    )
    async with _delayed_chat_server(0) as (base_url, stats):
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
                    "kind": kind,
                    "measured_candidates_count": 4,
                    "allocation": {"on_exhaustion": "cycle"},
                    **extra,
                },
            )
        )
        result = await run_benchmark(config)

    calls, _max_active, starts = stats()
    assert calls == 4
    assert result.summary.total == result.summary.succeeded == 4
    if kind == "historical":
        assert all(0.02 <= gap <= 0.08 for gap in (b - a for a, b in zip(starts, starts[1:])))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "extra"),
    [
        (
            "open-loop",
            {"request_rate": 500, "arrival": "deterministic", "concurrencies": 2},
        ),
        ("historical", {"time_scale": 1, "concurrencies": 2}),
    ],
)
async def test_arrival_driven_fail_rejects_a_short_pool_before_network_requests(
    tmp_path: Path,
    write_jsonl,
    kind: str,
    extra: dict[str, object],
) -> None:
    source = write_jsonl(
        f"{kind}-fail.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(2)
        ],
    )
    async with _delayed_chat_server(0) as (base_url, stats):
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
                    "kind": kind,
                    "measured_candidates_count": 4,
                    "allocation": {"on_exhaustion": "fail"},
                    **extra,
                },
            )
        )
        with pytest.raises(
            PreparationFailed,
            match="workload preparation failed",
        ):
            await run_benchmark(config)

    assert stats()[0] == 0


@pytest.mark.asyncio
async def test_unlimited_uses_the_frozen_allocation_as_its_only_in_flight_bound(
    tmp_path: Path,
    write_jsonl,
) -> None:
    source = write_jsonl(
        "unlimited.jsonl",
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
    async with _delayed_chat_server(0.05) as (base_url, stats):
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
                    "kind": "open-loop",
                    "concurrencies": "unlimited",
                    "request_rate": 500,
                    "arrival": "deterministic",
                    "measured_candidates_count": 4,
                },
            )
        )
        result = await run_benchmark(config)

    calls, max_active, _starts = stats()
    assert calls == 4
    assert max_active >= 3
    with sqlite3.connect(result.result_db) as connection:
        workload_config = connection.execute(
            "SELECT workload_config_json FROM trials WHERE run_id=?",
            (result.run_id,),
        ).fetchone()[0]
    assert '"max_in_flight_requests":4' in workload_config


@pytest.mark.asyncio
async def test_historical_unlimited_uses_the_frozen_allocation_as_its_only_in_flight_bound(
    tmp_path: Path,
    write_jsonl,
) -> None:
    source = write_jsonl(
        "historical-unlimited.jsonl",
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
    async with _delayed_chat_server(0.05) as (base_url, stats):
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
                    "kind": "historical",
                    "concurrencies": "unlimited",
                    "time_scale": 1,
                    "measured_candidates_count": 4,
                },
            )
        )
        result = await run_benchmark(config)

    calls, max_active, _starts = stats()
    assert calls == 4
    assert max_active >= 3
    with sqlite3.connect(result.result_db) as connection:
        workload_config = connection.execute(
            "SELECT workload_config_json FROM trials WHERE run_id=?",
            (result.run_id,),
        ).fetchone()[0]
    assert '"max_in_flight_requests":4' in workload_config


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
