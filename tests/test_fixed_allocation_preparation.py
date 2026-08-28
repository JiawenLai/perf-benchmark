from __future__ import annotations

from support import configured_effective_config

import json
from pathlib import Path

import pytest

from perf_benchmark.application.composition.assembly import build_plugin_graph
from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.application.preparation.selection_assembly import (
    SelectionAssemblyService,
    configured_selection_assembly,
)
from perf_benchmark.application.preparation.trial_assembly import (
    TrialAssemblyService,
    canonical_execution_workload,
    prepare_trial_run,
)
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    RequestCountWarmupPluginConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.application.preparation.workload_feed import ParquetWorkloadFeed
from perf_benchmark.datasets.preparation.media import MediaLimits
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.core.models import FeedPlan


def _config(
    tmp_path: Path,
    source: Path,
    *,
    records_per_trial: int,
    allocation: dict[str, str],
    warmup=None,
) -> EffectiveConfig:
    return configured_effective_config(
        target=TargetConfig(base_url="http://unused", model="model"),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "prepared",
        ),
        trials=ClosedLoopTrialsConfig(
            concurrencies=(1, 2),
            repetitions=2,
            measured_candidates_count=records_per_trial,
            allocation=allocation,
        ),
        warmup=warmup or DisabledWarmupPluginConfig(),
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )


def _source(tmp_path: Path, count: int) -> Path:
    path = tmp_path / "requests.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(
                {
                    "id": f"request-{index}",
                    "token_name": "user",
                    "created": f"2026-08-10T00:00:{index:02d}Z",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                    "messages": [{"role": "user", "content": str(index)}],
                }
            )
            for index in range(count)
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _prepared(config: EffectiveConfig):
    binding = resolve_dataset_profile_binding(config.dataset)
    workload = canonical_execution_workload(config)
    route = resolve_dataset_preparation_route(config.dataset, workload, profile_binding=binding)
    scope = PreparedDatasetScope.acquire(
        config.dataset,
        workload,
        route=route,
        global_seed=config.seed,
    )
    graph = build_plugin_graph(config, profile_binding=binding, input_kind=route.input_kind)
    return scope, workload, graph


def _prepare_run(config: EffectiveConfig, prepared, workload, graph):
    return prepare_trial_run(
        prepared,
        run_id="fixed-allocation",
        work_dir=config.results.database.parent / "selections",
        selection=config.selection,
        measured_demand=config.trials.measured_candidates_count,
        protocol=graph.plugin("protocol").name,
        protocol_capabilities=graph.plugin("protocol").capabilities,
        seed=config.seed,
        media_limits=MediaLimits(),
        workload_compilation=config._workload_compilation,
    )


def test_selection_publishes_candidate_order_before_selected_workload(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _source(tmp_path, 4),
        records_per_trial=1,
        allocation={"points": "disjoint", "repetitions": "disjoint", "on_exhaustion": "fail"},
    )
    scope, _workload, _graph = _prepared(config)
    try:
        service = configured_selection_assembly(
            tmp_path / "selections", SelectionConfigModel(), media_limits=MediaLimits()
        )
        pool = service.select(scope.prepared, run_id="candidate-order")

        assert pool.manifest.selected_count == 4
        assert not list((tmp_path / "selections").glob("prepared-workload-*"))
    finally:
        scope.release()


def test_fixed_allocation_is_frozen_before_selected_materialization(
    tmp_path: Path, monkeypatch
) -> None:
    config = _config(
        tmp_path,
        _source(tmp_path, 12),
        records_per_trial=2,
        allocation={"points": "disjoint", "repetitions": "disjoint", "on_exhaustion": "fail"},
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
    )
    scope, workload, graph = _prepared(config)
    allocations = []
    materialized = []
    original_allocate = TrialAssemblyService.allocate
    original_materialize = SelectionAssemblyService.materialize

    def record_allocate(self, pool, descriptions, **kwargs):
        result = original_allocate(self, pool, descriptions, **kwargs)
        allocations.extend(result.trials)
        return result

    def record_materialize(self, prepared, pool):
        assert allocations
        materialized.append(pool.selection_id)
        return original_materialize(self, prepared, pool)

    monkeypatch.setattr(TrialAssemblyService, "allocate", record_allocate)
    monkeypatch.setattr(SelectionAssemblyService, "materialize", record_materialize)
    try:
        prepared_run = _prepare_run(config, scope.prepared, workload, graph)

        allocation_identity = prepared_run.snapshot.initial_plans[0].allocation_hash
        repeated_run = _prepare_run(config, scope.prepared, workload, graph)

        assert materialized == [prepared_run.snapshot.selections[0].selection_id] * 2
        assert [
            (plan.allocation.measured.start, plan.allocation.measured.count)
            for plan in prepared_run.snapshot.initial_plans
        ] == [(4, 2), (6, 2), (8, 2), (10, 2)]
        assert all(
            len(plan.allocation.warmup_ids_hash) == 64
            and len(plan.allocation.measured_ids_hash) == 64
            for plan in prepared_run.snapshot.initial_plans
        )
        assert repeated_run.snapshot.initial_plans[0].allocation_hash == allocation_identity
    finally:
        scope.release()


def test_fixed_fail_shortfall_happens_before_selected_materialization(
    tmp_path: Path, monkeypatch
) -> None:
    config = _config(
        tmp_path,
        _source(tmp_path, 1),
        records_per_trial=1,
        allocation={"points": "disjoint", "repetitions": "disjoint", "on_exhaustion": "fail"},
    )
    scope, workload, graph = _prepared(config)

    def materialization_must_not_start(*_args, **_kwargs):
        raise AssertionError("materialization must follow allocation")

    monkeypatch.setattr(SelectionAssemblyService, "materialize", materialization_must_not_start)
    try:
        with pytest.raises(ValueError, match="shortfall=3"):
            _prepare_run(config, scope.prepared, workload, graph)
    finally:
        scope.release()


def test_fixed_post_materialization_failure_releases_prepared_workload(
    tmp_path: Path, monkeypatch
) -> None:
    config = _config(
        tmp_path,
        _source(tmp_path, 2),
        records_per_trial=1,
        allocation={"points": "reuse", "repetitions": "reuse", "on_exhaustion": "fail"},
    )
    scope, workload, graph = _prepared(config)
    monkeypatch.setattr(
        "perf_benchmark.application.preparation.trial_assembly.PreparedTrialRun",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("plan publication failed")),
    )
    try:
        with pytest.raises(RuntimeError, match="plan publication failed"):
            _prepare_run(config, scope.prepared, workload, graph)
        assert not list((tmp_path / "selections").glob("prepared-workload-*"))
        assert list((tmp_path / "selections").glob("selection-*")) == []
    finally:
        scope.release()


@pytest.mark.parametrize(
    ("allocation", "expected"),
    (
        (
            {"points": "reuse", "repetitions": "disjoint", "on_exhaustion": "fail"},
            [(0, 2), (2, 2), (0, 2), (2, 2)],
        ),
        (
            {"points": "disjoint", "repetitions": "reuse", "on_exhaustion": "fail"},
            [(0, 2), (0, 2), (2, 2), (2, 2)],
        ),
    ),
)
def test_fixed_allocation_combines_point_and_repetition_policies(
    tmp_path: Path,
    allocation: dict[str, str],
    expected: list[tuple[int, int]],
) -> None:
    config = _config(
        tmp_path,
        _source(tmp_path, 4),
        records_per_trial=2,
        allocation=allocation,
    )
    scope, workload, graph = _prepared(config)
    try:
        prepared_run = _prepare_run(config, scope.prepared, workload, graph)

        assert [
            (plan.allocation.measured.start, plan.allocation.measured.count)
            for plan in prepared_run.snapshot.initial_plans
        ] == expected
    finally:
        scope.release()


@pytest.mark.asyncio
async def test_fixed_cycle_keeps_one_finite_pool_and_materializes_it_once(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        _source(tmp_path, 2),
        records_per_trial=4,
        allocation={"points": "reuse", "repetitions": "reuse", "on_exhaustion": "cycle"},
    )
    scope, workload, graph = _prepared(config)
    try:
        prepared_run = _prepare_run(config, scope.prepared, workload, graph)
        selection = prepared_run.snapshot.selections[0]
        plan = prepared_run.snapshot.initial_plans[0]
        assert selection.prepared_workload is not None
        feed = ParquetWorkloadFeed(
            selection.prepared_workload,
            plan=FeedPlan(
                rank_start=plan.allocation.measured.start,
                rank_count=plan.allocation.measured.count,
                cycle=True,
                cycle_limit=plan.allocation.measured.count,
            ),
        )
        try:
            assert selection.manifest.selected_count == 2
            assert plan.allocation.measured.count == 4
            assert len(await feed.fetch_units_async()) == 4
        finally:
            await feed.close()
    finally:
        scope.release()
