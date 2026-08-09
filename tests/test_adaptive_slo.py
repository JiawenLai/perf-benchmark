from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web
from pydantic import ValidationError

from perf_benchmark.application import run_benchmark
from perf_benchmark.application.tuner import AdaptiveSloSearch, TrialObservation
from perf_benchmark.config.models import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    HistoricalTrialsConfig,
    MetricCriterionConfig,
    OpenLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.results.quality_config import QualityConfig
from perf_benchmark.core.adaptive_budget import calculate_adaptive_budget
from perf_benchmark.application.trial_assembly import _AdaptiveAllocationPool


def _criterion(metric: str = "ttft", statistic: str = "p95", threshold: str = "10s"):
    return MetricCriterionConfig(
        metric=metric,
        statistic=statistic,
        operator="<=",
        threshold=threshold,
    )


@asynccontextmanager
async def _concurrency_sensitive_target():
    active = 0

    async def handler(_request: web.Request):
        nonlocal active
        active += 1
        try:
            await asyncio.sleep(0.005 if active == 1 else 0.05)
            return web.json_response(
                {
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2},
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
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def test_slo_defaults_to_interpolated_and_keeps_declared_seed_order() -> None:
    trials = ClosedLoopTrialsConfig(
        concurrencies=[8, 2, 4],
        measured_candidates_count=4,
        slo={"criteria": [_criterion()]},
    )

    assert trials.concurrencies == (8, 2, 4)
    assert trials.slo is not None
    assert trials.slo.method == "interpolated"
    assert trials.slo.concurrency_tolerance == 1

    normalized = ClosedLoopTrialsConfig(
        concurrencies=1,
        measured_candidates_count=4,
        slo={"method": " BINARY ", "criteria": [_criterion()]},
    )
    assert normalized.slo is not None and normalized.slo.method == "binary"


def test_slo_rejects_retired_search_method() -> None:
    with pytest.raises(ValueError, match="search_method"):
        ClosedLoopTrialsConfig(
            concurrencies=[1, 4],
            measured_candidates_count=4,
            slo={"search_method": "binary", "criteria": [_criterion()]},
        )


@pytest.mark.parametrize("value", (None, 1, [], {"metric": "ttft"}))
def test_metric_criterion_rejects_malformed_objects_through_pydantic(value) -> None:
    with pytest.raises(ValidationError):
        MetricCriterionConfig.model_validate(value)


def test_binary_completes_first_bracket_without_later_seeds() -> None:
    search = AdaptiveSloSearch(
        (1, 4, 8, 16),
        method="binary",
        concurrency_tolerance=2,
    )
    observed: list[int] = []
    for passed, stop_passed in ((True, False), (False, True)):
        point = search.next_concurrency()
        observed.append(point)
        search.record(
            point,
            TrialObservation(
                slo_passed=passed,
                stop_passed=stop_passed,
                values={},
            ),
        )
    assert observed == [1, 4]
    assert search.bracket == (1, 4)
    assert search.next_concurrency() == 2
    search.record(2, TrialObservation(slo_passed=True, stop_passed=False, values={}))
    assert search.next_concurrency() is None
    assert search.snapshot().diagnostic == "bracket_complete"


def test_interpolated_uses_projection_values_and_midpoint_fallback() -> None:
    search = AdaptiveSloSearch(
        (1, 10, 20),
        method="interpolated",
        concurrency_tolerance=1,
        criteria=(_criterion(threshold="100ms"),),
    )
    assert search.next_concurrency() == 1
    search.record(1, TrialObservation(slo_passed=True, stop_passed=False, values={"ttft.p95": 20.0}))
    assert search.next_concurrency() == 10
    search.record(10, TrialObservation(slo_passed=True, stop_passed=False, values={"ttft.p95": 80.0}))
    assert search.next_concurrency() == 20
    search.record(20, TrialObservation(slo_passed=False, stop_passed=False, values={"ttft.p95": 180.0}))
    assert search.next_concurrency() == 12

    fallback = AdaptiveSloSearch((1, 8), method="interpolated", concurrency_tolerance=1)
    assert fallback.next_concurrency() == 1
    fallback.record(1, TrialObservation(slo_passed=True, stop_passed=False, values={}))
    assert fallback.next_concurrency() == 8
    fallback.record(8, TrialObservation(slo_passed=False, stop_passed=False, values={}))
    assert fallback.next_concurrency() == 4


def test_stop_only_controls_seed_expansion_and_no_bracket_is_diagnostic() -> None:
    search = AdaptiveSloSearch((1, 4, 8), method="binary", concurrency_tolerance=1)
    assert search.next_concurrency() == 1
    search.record(1, TrialObservation(slo_passed=True, stop_passed=True, values={}))
    assert search.next_concurrency() is None
    assert search.snapshot().diagnostic == "no_bracket:stop_criterion"


def test_hard_failure_overrides_bracket_and_stop() -> None:
    search = AdaptiveSloSearch((1, 4, 8), method="binary", concurrency_tolerance=1)
    assert search.next_concurrency() == 1
    search.record(
        1,
        TrialObservation(
            slo_passed=True,
            stop_passed=True,
            values={},
            hard_failure="client_health",
        ),
    )
    assert search.next_concurrency() is None
    assert search.snapshot().diagnostic == "hard_failure:client_health"

    unqualified = AdaptiveSloSearch((1, 4), method="binary")
    assert unqualified.next_concurrency() == 1
    unqualified.record(
        1,
        TrialObservation(slo_passed=True, stop_passed=False, values={}, qualified=False),
    )
    assert unqualified.next_concurrency() is None
    assert unqualified.snapshot().diagnostic == "hard_failure:unqualified_projection"


def test_bracket_uses_a_higher_failure_when_the_lowest_seed_failed() -> None:
    search = AdaptiveSloSearch((1, 4, 8), method="binary")
    for concurrency, passed in ((1, False), (4, True), (8, False)):
        assert search.next_concurrency() == concurrency
        search.record(
            concurrency,
            TrialObservation(slo_passed=passed, stop_passed=False, values={}),
        )

    assert search.bracket == (4, 8)
    assert search.next_concurrency() == 6


def test_adaptive_budget_uses_tolerance_for_interpolated_path() -> None:
    budget = calculate_adaptive_budget(
        concurrencies=(1, 8),
        method="interpolated",
        concurrency_tolerance=3,
        measured_count_multiplier=2,
        measured_allocation="disjoint",
        warmup_kind="disabled",
    )

    assert budget.maximum_trials == 2 + (8 - 1 - 3)
    assert budget.measured_reserved == (1 + 8 + 7 + 6 + 5 + 4) * 2


def test_binary_budget_reserves_seed_prefix_and_one_midpoint_path() -> None:
    budget = calculate_adaptive_budget(
        concurrencies=(1, 4, 8),
        method="binary",
        concurrency_tolerance=1,
        measured_count_multiplier=10,
        measured_allocation="disjoint",
        warmup_kind="request-count",
        warmup_count=1,
    )

    assert budget.maximum_trials == 5
    assert budget.warmup_reserved == 5
    assert budget.measured_reserved == 260


def test_adaptive_budget_keeps_warmup_disjoint_for_reused_repetitions() -> None:
    budget = calculate_adaptive_budget(
        concurrencies=(1, 4),
        method="binary",
        concurrency_tolerance=1,
        measured_count_multiplier=2,
        measured_allocation="reuse",
        warmup_kind="request-count",
        warmup_count=3,
        repetitions=3,
        repetition_allocation="same_selection",
    )

    assert budget.maximum_trials == 4
    assert budget.warmup_reserved == 36
    assert budget.measured_reserved == 8


def test_adaptive_warmup_grouping_follows_reuse_policy() -> None:
    pool = _AdaptiveAllocationPool(
        selection=None,
        budget=calculate_adaptive_budget(
            concurrencies=(1, 4),
            method="binary",
            concurrency_tolerance=1,
            measured_count_multiplier=1,
            measured_allocation="reuse",
            warmup_kind="disabled",
        ),
        measured_count=1,
        measured_count_multiplier=None,
        points="reuse",
        repetitions="reuse",
        on_exhaustion="cycle",
    )

    assert pool._warmup_group_key("point-a", 1) == "all-points"
    assert pool._warmup_group_key("point-b", 2) == "all-points"


def test_interpolated_budget_stays_compact_for_huge_concurrency() -> None:
    budget = calculate_adaptive_budget(
        concurrencies=(1, 10**12),
        method="interpolated",
        concurrency_tolerance=10**12 - 4,
        measured_count_multiplier=10,
        measured_allocation="disjoint",
        warmup_kind="request-ratio",
        warmup_ratio=0.1,
    )

    assert budget.maximum_trials == 5
    assert budget.possible_concurrencies.__sizeof__() < 64
    assert budget.required_units > 10**12


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("trials", "capacity_field"),
    [
        (
            ClosedLoopTrialsConfig(
                concurrencies=[1, 3, 5],
                measured_candidates_count=12,
                slo={
                    "method": "binary",
                    "concurrency_tolerance": 1,
                    "criteria": [_criterion(statistic="mean", threshold="20ms")],
                },
            ),
            "concurrency",
        ),
        (
            OpenLoopTrialsConfig(
                concurrencies=[1, 3, 5],
                request_rate=500,
                arrival="deterministic",
                measured_candidates_count=12,
                slo={
                    "method": "binary",
                    "concurrency_tolerance": 1,
                    "criteria": [_criterion(statistic="mean", threshold="20ms")],
                },
            ),
            "max_in_flight_requests",
        ),
        (
            HistoricalTrialsConfig(
                concurrencies=[1, 3, 5],
                measured_candidates_count=12,
                slo={
                    "method": "binary",
                    "concurrency_tolerance": 1,
                    "criteria": [_criterion(statistic="mean", threshold="20ms")],
                },
            ),
            "max_in_flight_requests",
        ),
    ],
)
async def test_run_benchmark_completes_seed_prefix_and_first_bracket(
    tmp_path, write_jsonl, trials, capacity_field
) -> None:
    source = write_jsonl(
        "adaptive-slo.jsonl",
            [
                {
                    "id": str(index),
                    "token_name": str(index),
                    "created": "2024-01-01T00:00:00+00:00",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                    "messages": [{"role": "user", "content": str(index)}],
                }
                for index in range(12)
            ],
    )
    async with _concurrency_sensitive_target() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    profile="openai-messages",
                    work_dir=tmp_path / "work",
                ),
                trials=trials,
                warmup=DisabledWarmupPluginConfig(),
                quality=QualityConfig(
                    steady={"min_occupancy_ratio": 0.5, "min_duration_s": 0.001}
                ),
                results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
            )
        )

    with sqlite3.connect(result.result_db) as connection:
        rows = connection.execute(
            "SELECT workload_config_json FROM trials WHERE run_id=? ORDER BY started_at",
            (result.run_id,),
        ).fetchall()
        manifest = connection.execute(
            "SELECT manifest_json FROM runs WHERE run_id=?", (result.run_id,)
        ).fetchone()[0]
    assert [json.loads(row[0])[capacity_field] for row in rows] == [1, 3, 2]
    assert "adaptive-template" in json.loads(manifest)["components"]["workload"]
    assert result.capacity_search is not None
    assert result.capacity_search.bracket == (1, 2)
    assert result.capacity_search.diagnostic == "bracket_complete"


@pytest.mark.asyncio
async def test_run_benchmark_finishes_all_seeds_without_a_bracket(tmp_path, write_jsonl) -> None:
    source = write_jsonl(
        "adaptive-no-bracket.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(4)
        ],
    )
    async with _concurrency_sensitive_target() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    profile="openai-messages",
                    work_dir=tmp_path / "work",
                ),
                trials=ClosedLoopTrialsConfig(
                    concurrencies=[1, 2],
                    measured_candidates_count=4,
                    slo={"criteria": [_criterion(statistic="mean", threshold="10s")]},
                ),
                warmup=DisabledWarmupPluginConfig(),
                quality=QualityConfig(
                    steady={"min_occupancy_ratio": 0.5, "min_duration_s": 0.001}
                ),
                results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
            )
        )

    assert result.capacity_search is not None
    assert result.capacity_search.tested == ((1, True), (2, True))
    assert result.capacity_search.bracket is None
    assert result.capacity_search.diagnostic.startswith("no_bracket:")
    assert "concurrency range" in result.capacity_search.diagnostic


@pytest.mark.asyncio
async def test_adaptive_cycle_reuses_a_short_frozen_pool_for_finite_occurrences(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "adaptive-cycle.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(2)
        ],
    )
    async with _concurrency_sensitive_target() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    profile="openai-messages",
                    work_dir=tmp_path / "work",
                ),
                trials=ClosedLoopTrialsConfig(
                    concurrencies=[1, 2],
                    measured_candidates_count=4,
                    allocation={"on_exhaustion": "cycle"},
                    slo={"criteria": [_criterion(statistic="mean", threshold="10s")]},
                ),
                warmup=DisabledWarmupPluginConfig(),
                quality=QualityConfig(
                    steady={"min_occupancy_ratio": 0.5, "min_duration_s": 0.001}
                ),
                results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
            )
        )

    with sqlite3.connect(result.result_db) as connection:
        counts = connection.execute(
            "SELECT trial_id, COUNT(*) FROM logical_requests "
            "WHERE trial_id IN (SELECT trial_id FROM trials WHERE run_id=?) "
            "GROUP BY trial_id ORDER BY trial_id",
            (result.run_id,),
        ).fetchall()
    assert [count for _, count in counts] == [4, 4]
    assert result.capacity_search is not None
    assert result.capacity_search.tested == ((1, True), (2, True))
