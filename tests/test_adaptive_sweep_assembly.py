from __future__ import annotations

import pytest
from pydantic import TypeAdapter

from perf_benchmark.application.components import build_component_graph
from perf_benchmark.application.trial_assembly import (
    AdaptiveSweepAllocationPool,
    RequestCountWarmupPluginConfig,
    SweepTrialPlannerPluginConfig,
    adaptive_sweep_budget,
    prepare_trial_run,
)
from perf_benchmark.application.tuner import TrialObservation
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    QualityConfig,
    ResultsConfig,
    TargetConfig,
    TrialMetricCriterionConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.config.models import SelectionConfigModel
from perf_benchmark.core.models import CriteriaLogic
from perf_benchmark.datasets.pipeline.allocation import RankRange
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder


def _adaptive(**updates):
    values = {
        "mode": "adaptive",
        "concurrencies": (1, 4, 8),
        "search_method": "binary",
        "concurrency_tolerance": 1,
        "repetitions": 1,
        "min_valid_repetitions": 1,
    }
    values.update(updates)
    return SweepTrialPlannerPluginConfig(**values)


def _trial_run(
    tmp_path,
    source,
    prepared,
    *,
    run_id="run",
    selection=None,
    trials=None,
    capacity_criteria=None,
):
    selection = selection or SelectionConfigModel(measured_count_multiplier=10)
    trials = trials or _adaptive()
    capacity_criteria = capacity_criteria or (
        TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    warmup = RequestCountWarmupPluginConfig()
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://unused", model="model"),
        dataset=DatasetConfig(
            path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"
        ),
        selection=selection,
        workload=workload,
        trials=trials,
        warmup=warmup,
        quality=QualityConfig(capacity=capacity_criteria),
        results=ResultsConfig(database=tmp_path / f"{run_id}.db", reporters=()),
    )
    return prepare_trial_run(
        prepared,
        run_id=run_id,
        work_dir=tmp_path / f"{run_id}-selections",
        selection=selection,
        workload=workload,
        trials=trials,
        warmup=warmup,
        capacity_criteria=capacity_criteria,
        capacity_logic=CriteriaLogic.ALL,
        component_graph=build_component_graph(config),
    )


class AdaptiveSweepBudgetPlanner:
    def __init__(self, *, selection, trials, warmup, capacity_criteria, workload=None) -> None:
        self.values = selection, trials, warmup, capacity_criteria

    def budget(self):
        return adaptive_sweep_budget(*self.values)


def test_adaptive_config_requires_capacity_and_forbids_length_pairs() -> None:
    with pytest.raises(ValueError, match="length_pairs"):
        _adaptive(length_pairs=((128, 32),))
    with pytest.raises(ValueError, match="capacity criteria"):
        AdaptiveSweepBudgetPlanner(
            selection=SelectionConfigModel(measured_count_multiplier=10),
            workload=FixedConcurrencyConfig(concurrency=1),
            trials=_adaptive(),
            warmup=RequestCountWarmupPluginConfig(),
            capacity_criteria=(),
        ).budget()


def test_adaptive_worst_case_budget_uses_multiplier_without_interpolation() -> None:
    planner = AdaptiveSweepBudgetPlanner(
        selection=SelectionConfigModel(
            measured_count_multiplier=10,
            measured_allocation="disjoint",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        trials=_adaptive(),
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    )

    budget = planner.budget()

    assert budget.possible_concurrencies == range(1, 9)
    assert budget.maximum_trials == 5
    assert budget.warmup_reserved == 5
    assert budget.measured_reserved == 260
    assert budget.required_units == 265


def test_adaptive_reuse_reserves_maximum_trial_measurement_but_all_warmups() -> None:
    budget = AdaptiveSweepBudgetPlanner(
        selection=SelectionConfigModel(
            measured_count_multiplier=10,
            measured_allocation="reuse",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        trials=_adaptive(),
        warmup=RequestCountWarmupPluginConfig(count=2, concurrency=1),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    ).budget()

    assert budget.warmup_reserved == budget.maximum_trials * 2
    assert budget.measured_reserved == 80
    assert budget.required_units == budget.warmup_reserved + 80


def test_adaptive_disjoint_pool_claims_dynamic_multiplier_counts_without_recycling() -> None:
    pool = AdaptiveSweepAllocationPool(
        budget=AdaptiveSweepBudgetPlanner(
            selection=SelectionConfigModel(
                measured_count_multiplier=10,
                measured_allocation="disjoint",
            ),
            workload=FixedConcurrencyConfig(concurrency=1),
            trials=_adaptive(),
            warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
            capacity_criteria=(
                TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
            ),
        ).budget(),
        measured_allocation="disjoint",
        measured_count_multiplier=10,
        warmup_count=1,
    )

    first = pool.claim("trial-1", concurrency=1)
    inserted = pool.claim("trial-2", concurrency=6)

    assert first.warmup == RankRange(0, 1)
    assert inserted.warmup == RankRange(1, 1)
    assert first.measured == RankRange(5, 10)
    assert inserted.measured == RankRange(15, 60)
    assert pool.unused_reserved > 0


def test_adaptive_reuse_pool_shares_measured_origin_and_never_uses_warmup_ranks() -> None:
    budget = AdaptiveSweepBudgetPlanner(
        selection=SelectionConfigModel(
            measured_count_multiplier=10,
            measured_allocation="reuse",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        trials=_adaptive(),
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    ).budget()
    pool = AdaptiveSweepAllocationPool(
        budget=budget,
        measured_allocation="reuse",
        measured_count_multiplier=10,
        warmup_count=1,
    )

    one = pool.claim("trial-1", concurrency=1)
    eight = pool.claim("trial-2", concurrency=8)

    assert one.measured.start == eight.measured.start == budget.warmup_reserved
    assert (one.measured.count, eight.measured.count) == (10, 80)
    assert one.warmup.stop <= budget.warmup_reserved
    assert eight.warmup.stop <= budget.warmup_reserved


def test_adaptive_pool_rejects_selection_shortage_before_any_claim() -> None:
    budget = AdaptiveSweepBudgetPlanner(
        selection=SelectionConfigModel(measured_count_multiplier=10),
        workload=FixedConcurrencyConfig(concurrency=1),
        trials=_adaptive(),
        warmup=RequestCountWarmupPluginConfig(),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    ).budget()

    with pytest.raises(ValueError, match="before network requests") as captured:
        AdaptiveSweepAllocationPool(
            budget=budget,
            measured_allocation="disjoint",
            measured_count_multiplier=10,
            warmup_count=1,
            eligible_count=budget.required_units - 1,
        )

    assert f"required={budget.required_units}" in str(captured.value)
    assert "shortfall=1" in str(captured.value)


def test_interpolated_budget_reserves_every_possible_interior_concurrency() -> None:
    budget = AdaptiveSweepBudgetPlanner(
        selection=SelectionConfigModel(
            measured_count_multiplier=10,
            measured_allocation="disjoint",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        trials=_adaptive(search_method="interpolated"),
        warmup=RequestCountWarmupPluginConfig(),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    ).budget()

    assert budget.possible_concurrencies == range(1, 9)
    assert budget.maximum_trials == 8
    assert budget.warmup_reserved == 8
    assert budget.measured_reserved == 360


@pytest.mark.parametrize("search_method", ["binary", "interpolated"])
def test_adaptive_budget_is_compact_for_huge_concurrency(search_method) -> None:
    maximum = 10**12
    budget = AdaptiveSweepBudgetPlanner(
        selection=SelectionConfigModel(
            measured_count_multiplier=10,
            measured_allocation="disjoint",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        trials=_adaptive(
            concurrencies=(1, maximum),
            search_method=search_method,
        ),
        warmup=TypeAdapter(WarmupPlannerPluginConfig).validate_python(
            {"kind": "request-ratio", "ratio": 0.1}
        ),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    ).budget()

    assert budget.possible_concurrencies == range(1, maximum + 1)
    assert budget.possible_concurrencies.__sizeof__() < 64
    assert budget.required_units > maximum


def test_adaptive_search_claims_frozen_allocations_without_planning_ranks(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "adaptive.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(265)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared"))
    trial_run = _trial_run(
        tmp_path,
        source,
        prepared,
        selection=SelectionConfigModel(
            measured_count_multiplier=10,
            measured_allocation="disjoint",
        ),
        trials=_adaptive(),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    )

    observed, allocation_hashes = [], []
    for passed in (True, True, False, False, True):
        entry = trial_run.next_entry()
        plan = entry.plan
        allocation_hashes.append(plan.allocation_hash)
        observed.append(
            (
                plan.trial_id,
                plan.workload.concurrency,
                plan.allocation.warmup.start,
                plan.allocation.measured.start,
                plan.allocation.measured.count,
            )
        )
        trial_run.record(
            entry, TrialObservation(passed, True, {"ttft_mean": 50 if passed else 150})
        )

    assert observed == [
        ("run-trial-0001", 1, 0, 5, 10),
        ("run-trial-0002", 4, 1, 15, 40),
        ("run-trial-0003", 8, 2, 55, 80),
        ("run-trial-0004", 6, 3, 135, 60),
        ("run-trial-0005", 5, 4, 195, 50),
    ]
    assert trial_run.next_entry() is None
    assert all(allocation_hashes)


def test_adaptive_allocation_identity_excludes_run_specific_trial_id(tmp_path, write_jsonl) -> None:
    source = write_jsonl(
        "adaptive-identity.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(265)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "identity-prepared"))
    selection = SelectionConfigModel(measured_count_multiplier=10)
    criteria = (TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),)
    first = (
        _trial_run(
            tmp_path,
            source,
            prepared,
            run_id="run-a",
            selection=selection,
            capacity_criteria=criteria,
        )
        .next_entry()
        .plan
    )
    second = (
        _trial_run(
            tmp_path,
            source,
            prepared,
            run_id="run-b",
            selection=selection,
            capacity_criteria=criteria,
        )
        .next_entry()
        .plan
    )

    assert first.trial_id != second.trial_id
    assert first.allocation_hash == second.allocation_hash


def test_adaptive_preparation_uses_sweep_plugin_and_public_trial_cursor(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "adaptive-planner-binding.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(265)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "binding-prepared"))
    trial_run = _trial_run(
        tmp_path,
        source,
        prepared,
        selection=SelectionConfigModel(measured_count_multiplier=10),
        trials=_adaptive(),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
    )

    assert [binding.name for binding in trial_run.snapshot.plugin_bindings] == [
        "sweep",
        "request-count",
    ]
    assert trial_run.snapshot.max_in_flight_requests == 8
    assert trial_run.next_entry().plan.workload.concurrency == 1
