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
    RequestRatioWarmupPluginConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.results.quality_config import QualityConfig
from perf_benchmark.core.adaptive_budget import calculate_adaptive_budget
from perf_benchmark.application.trial_assembly import (
    SelectionAssemblyService,
)
from perf_benchmark.datasets.preparation.media import MediaLimits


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


def test_adaptive_cycle_rejects_empty_selection_before_materialization(tmp_path, monkeypatch) -> None:
    from perf_benchmark.application.components import build_plugin_graph
    from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
    from perf_benchmark.application.dataset_preparation import (
        resolve_dataset_preparation_route,
        resolve_dataset_profile_binding,
    )
    from perf_benchmark.application.trial_assembly import canonical_execution_workload, prepare_trial_run
    from perf_benchmark.config import DatasetConfig
    from perf_benchmark.datasets.selection_config import SelectionConfigModel

    source = tmp_path / "adaptive-empty-selection.jsonl"
    source.write_text(
        '{"id":"only","token_name":"only","created":"2026-08-10T00:00:00Z",'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},"messages":[{"role":"user",'
        '"content":"only"}]}\n',
        encoding="utf-8",
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://unused", model="m"),
        dataset=DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "work"),
        selection=SelectionConfigModel(minimum_input_tokens=100),
        trials=ClosedLoopTrialsConfig(
            concurrencies=[1, 2],
            measured_candidates_count="x1",
            allocation={"on_exhaustion": "cycle"},
            slo={"criteria": [_criterion()]},
        ),
        warmup=DisabledWarmupPluginConfig(),
        quality=QualityConfig(steady={"min_occupancy_ratio": 0.5, "min_duration_s": 0.001}),
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )
    binding = resolve_dataset_profile_binding(config.dataset)
    workload = canonical_execution_workload(config)
    route = resolve_dataset_preparation_route(config.dataset, workload, profile_binding=binding)
    scope = PreparedDatasetScope.acquire(config.dataset, workload, route=route, global_seed=config.seed)
    graph = build_plugin_graph(config, profile_binding=binding, input_kind=route.input_kind)
    materialized = False

    original_materialize = SelectionAssemblyService.materialize

    def record_materialize(*args, **kwargs):
        nonlocal materialized
        materialized = True
        return original_materialize(*args, **kwargs)

    monkeypatch.setattr(
        "perf_benchmark.application.trial_assembly.SelectionAssemblyService.materialize",
        record_materialize,
    )
    with pytest.raises(ValueError, match="cannot cycle an empty Selection"):
        prepare_trial_run(
            scope.prepared,
            run_id="adaptive-empty",
            work_dir=tmp_path / "selections",
            selection=config.selection,
            measured_demand=config.trials.measured_candidates_count,
            workload=workload,
            capacity_criteria=config.quality.capacity,
            capacity_logic=config.quality.capacity_logic,
            plugin_graph=graph,
            media_limits=MediaLimits(),
            trial_config=config.trials,
            warmup=config.warmup,
        )
    assert not materialized
    scope.release()


def test_adaptive_fail_shortfall_precedes_selected_materialization(tmp_path, monkeypatch) -> None:
    from perf_benchmark.application.components import build_plugin_graph
    from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
    from perf_benchmark.application.dataset_preparation import (
        resolve_dataset_preparation_route,
        resolve_dataset_profile_binding,
    )
    from perf_benchmark.application.trial_assembly import canonical_execution_workload, prepare_trial_run

    source = tmp_path / "adaptive-fail-shortfall.jsonl"
    source.write_text(
        '{"id":"only","token_name":"only","created":"2026-08-10T00:00:00Z",'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},"messages":[{"role":"user",'
        '"content":"only"}]}\n',
        encoding="utf-8",
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://unused", model="m"),
        dataset=DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "work"),
        trials=ClosedLoopTrialsConfig(
            concurrencies=[1, 2],
            measured_candidates_count=4,
            allocation={"on_exhaustion": "fail"},
            slo={"criteria": [_criterion()]},
        ),
        warmup=DisabledWarmupPluginConfig(),
        quality=QualityConfig(steady={"min_occupancy_ratio": 0.5, "min_duration_s": 0.001}),
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )
    binding = resolve_dataset_profile_binding(config.dataset)
    workload = canonical_execution_workload(config)
    route = resolve_dataset_preparation_route(config.dataset, workload, profile_binding=binding)
    scope = PreparedDatasetScope.acquire(config.dataset, workload, route=route, global_seed=config.seed)
    graph = build_plugin_graph(config, profile_binding=binding, input_kind=route.input_kind)

    monkeypatch.setattr(
        SelectionAssemblyService,
        "materialize",
        lambda *_args, **_kwargs: pytest.fail("adaptive shortfall reached materialization"),
    )
    try:
        with pytest.raises(ValueError, match="required=4, available=1, shortfall=3"):
            prepare_trial_run(
                scope.prepared,
                run_id="adaptive-fail",
                work_dir=tmp_path / "selections",
                selection=config.selection,
                measured_demand=config.trials.measured_candidates_count,
                workload=workload,
                capacity_criteria=config.quality.capacity,
                capacity_logic=config.quality.capacity_logic,
                plugin_graph=graph,
                media_limits=MediaLimits(),
                trial_config=config.trials,
                warmup=config.warmup,
            )
    finally:
        scope.release()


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


def test_pending_adaptive_point_cannot_be_advanced_by_online_observation() -> None:
    search = AdaptiveSloSearch((1, 8), method="binary", concurrency_tolerance=1)
    assert search.next_concurrency() == 1
    with pytest.raises(ValueError, match="pending concurrency"):
        search.record(
            8,
            TrialObservation(slo_passed=False, stop_passed=False, values={}),
        )
    assert search.next_concurrency() == 1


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


@pytest.mark.parametrize(
    ("point_allocation", "repetition_allocation", "expected_warmup"),
    (
        ("reuse", "same_selection", 3),
        ("reuse", "disjoint_selection", 9),
        ("disjoint", "same_selection", 12),
        ("disjoint", "disjoint_selection", 36),
    ),
)
def test_adaptive_budget_applies_both_allocation_axes_to_warmup(
    point_allocation: str,
    repetition_allocation: str,
    expected_warmup: int,
) -> None:
    budget = calculate_adaptive_budget(
        concurrencies=(1, 4),
        method="binary",
        concurrency_tolerance=1,
        measured_count_multiplier=2,
        measured_allocation=point_allocation,
        warmup_kind="request-count",
        warmup_count=3,
        repetitions=3,
        repetition_allocation=repetition_allocation,
    )

    assert budget.warmup_reserved == expected_warmup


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
                    "criteria": [_criterion(statistic="am", threshold="20ms")],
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
                    "criteria": [_criterion(statistic="am", threshold="20ms")],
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
                    "criteria": [_criterion(statistic="am", threshold="20ms")],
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
        component_graph_hash = connection.execute(
            "SELECT component_graph_hash FROM runs WHERE run_id=?", (result.run_id,)
        ).fetchone()[0]
    assert [json.loads(row[0])[capacity_field] for row in rows] == [1, 3, 2]
    assert component_graph_hash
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
                    slo={"criteria": [_criterion(statistic="am", threshold="10s")]},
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
@pytest.mark.parametrize(
    ("source_count", "expected_pool_size", "expected_diagnostics"),
    (
        (
            2,
            2,
            [
                {"eligible_count": 2, "reason": "eligible", "stage": "selection"},
                {"reason": "selected", "selected_count": 2, "stage": "selection"},
                {
                    "actual_pool_size": 2,
                    "after_count": 2,
                    "before_count": 4,
                    "demand_envelope": 4,
                    "reason": "cycle-shortfall",
                    "stage": "allocation-pool",
                },
            ],
        ),
        (
            10,
            4,
            [
                {"eligible_count": 10, "reason": "eligible", "stage": "selection"},
                {"reason": "selected", "selected_count": 4, "stage": "selection"},
            ],
        ),
    ),
)
async def test_adaptive_cycle_bounds_or_reuses_the_frozen_pool(
    tmp_path, write_jsonl, source_count, expected_pool_size, expected_diagnostics
) -> None:
    source = write_jsonl(
        f"adaptive-cycle-{source_count}.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(source_count)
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
                    slo={"criteria": [_criterion(statistic="am", threshold="10s")]},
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
        selection = connection.execute(
            "SELECT eligible_count, selection_diagnostics_json FROM trials "
            "WHERE run_id=? ORDER BY started_at LIMIT 1",
            (result.run_id,),
        ).fetchone()
    assert [count for _, count in counts] == [4, 4]
    assert selection[0] == expected_pool_size
    assert json.loads(selection[1]) == expected_diagnostics
    assert result.capacity_search is not None
    assert result.capacity_search.tested == ((1, True), (2, True))


@pytest.mark.asyncio
async def test_adaptive_point_reuse_reserves_non_overlapping_repetition_warmups(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "adaptive-warmup-envelope.jsonl",
        [
            {
                "id": str(index),
                "token_name": str(index),
                "created": "2024-01-01T00:00:00+00:00",
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(32)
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
                    concurrencies=[1, 4],
                    repetitions=2,
                    measured_candidates_count="x2",
                    allocation={"points": "reuse", "repetitions": "disjoint"},
                    slo={"criteria": [_criterion(statistic="am", threshold="10s")]},
                ),
                warmup=RequestRatioWarmupPluginConfig(ratio=1, concurrency=1),
                quality=QualityConfig(
                    steady={"min_occupancy_ratio": 0.5, "min_duration_s": 0.001}
                ),
                results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
            )
        )

    with sqlite3.connect(result.result_db) as connection:
        allocations = connection.execute(
            "SELECT warmup_rank_start, warmup_rank_count FROM trials "
            "WHERE run_id=? ORDER BY started_at",
            (result.run_id,),
        ).fetchall()

    assert allocations == [(0, 2), (8, 2), (0, 8), (8, 8)]
