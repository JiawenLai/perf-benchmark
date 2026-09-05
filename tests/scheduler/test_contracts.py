from operator import setitem
from typing import cast
import pytest

from perf_benchmark.pipeline.contracts.facts import (
    ComparisonPoint,
    LoadProfile,
    RepetitionPlan,
    ResourceLimits,
    TrialFact,
    TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.scheduler import StopPlan, TrialPlan


def test_trial_plan_exposes_only_typed_cross_stage_facts():
    plan = TrialPlan(
        name="closed-loop",
        stop=StopPlan(session_count=3, on_exhausted="error"),
        resources=ResourceLimits(
            ready_capacity=2,
            max_pending_sessions=2,
            max_pending_requests=2,
        ),
        load_profile=LoadProfile(
            "single-turn-closed-loop",
            target_concurrency=2,
            max_active_sessions=2,
            max_concurrency=2,
        ),
        comparison=ComparisonPoint("concurrency", "max_concurrency", 2, "requests"),
        repetition=RepetitionPlan(1, 2),
        request_parameters={"temperature": 0.2},
        metadata={"source": "test"},
    )

    assert plan.load_profile.target_concurrency == 2
    assert plan.resources.ready_capacity == 2
    assert plan.request_parameters == {"temperature": 0.2}
    with pytest.raises(TypeError):
        setitem(cast(dict, plan.request_parameters), "temperature", 1)


def test_trial_fact_is_an_immutable_final_scheduler_snapshot():
    fact = TrialFact(
        trial_id="trial-1",
        status="succeeded",
        load_profile=LoadProfile("single-turn-open-loop", target_request_rate=5.0),
        resource_limits=ResourceLimits(4, 8, 8),
        comparison=None,
        repetition=RepetitionPlan(),
        scheduling=TrialSchedulingFact(
            offered_sessions=4,
            admitted_sessions=4,
            completed_sessions=4,
            offered_attempts=4,
            admitted_attempts=4,
            completed_attempts=4,
            drain_duration_ms=1.5,
            demand_limited=True,
            demand_exhausted=True,
            termination_reason="session_count_reached",
        ),
    )

    assert fact.scheduling.completed_attempts == 4
    with pytest.raises(AttributeError):
        setattr(fact, "status", "failed")


@pytest.mark.parametrize(
    "factory,match",
    [
        (lambda: StopPlan(session_count=1, duration_s=1), "exactly one"),
        (lambda: RepetitionPlan(2, 1), "cannot exceed"),
        (lambda: LoadProfile("", target_concurrency=1), "mode"),
        (lambda: ResourceLimits(0, 1, 1), "ready_capacity"),
    ],
)
def test_scheduler_contract_rejects_ambiguous_or_invalid_plans(factory, match):
    with pytest.raises(ValueError, match=match):
        factory()
