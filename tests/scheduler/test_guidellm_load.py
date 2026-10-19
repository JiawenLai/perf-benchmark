"""GuideLLM prefetch (a50aefb994) and sweep rampup (e608371f68).

Not covered by PyPI guidellm==0.8.1.
"""

import pytest

from perf_benchmark.pipeline.scheduling.mechanics import RateClock
from perf_benchmark.plugins.scheduler.single_turn_open_loop import validate
from perf_benchmark.plugins.scheduler.single_turn_open_loop.guidellm import (
    GuidellmSweepProfile,
    RequestGraph,
    SweepBenchmark,
    SyntheticRequestDataset,
    normalize_prefetch,
    open_sessions,
    plan_for_step,
    prefetch_count,
    prefetch_requests,
    prefetch_sessions,
)
from tests.scheduler.test_load_models import _Trials, _ctx, _plugin


def _graph(payloads):
    return RequestGraph(tuple(payloads))


def test_prefetch_modes_keep_crossing_graphs_and_identity():
    assert normalize_prefetch(0) == 0
    assert normalize_prefetch("none") == 0
    assert normalize_prefetch(-1) == "all"
    assert normalize_prefetch("-1") == "all"
    assert normalize_prefetch(-1.0) == "all"
    assert normalize_prefetch("all") == "all"
    assert normalize_prefetch("start") == "start"
    assert normalize_prefetch(3) == 3
    with pytest.raises(ValueError, match="prefetch"):
        normalize_prefetch("many")

    graphs = [_graph(["a", "b", "c"]), _graph(["d"])]
    pulled = []

    def source():
        yield graphs[0]
        pulled.append("d")
        yield graphs[1]

    prefetched = prefetch_requests(source(), 2)
    assert pulled == []
    assert next(prefetched) is graphs[0]
    assert pulled == []
    assert next(prefetched) is graphs[1]

    same = [_graph(["a"])]
    assert prefetch_requests(same, 0) is same
    finite = [_graph(["a"]), _graph(["b"])]
    assert prefetch_requests(finite, "all") == finite
    assert prefetch_count("start", startup_limit=4) == 4
    assert prefetch_count("start", startup_limit=None) == 0


def test_prefetch_all_rejects_infinite_synthetic_before_iteration():
    dataset = SyntheticRequestDataset()
    assert dataset.is_infinite()
    with pytest.raises(ValueError, match="infinite dataset"):
        prefetch_requests(dataset, "all")
    assert dataset.pulled == 0
    with pytest.raises(ValueError, match="infinite dataset"):
        prefetch_requests(dataset, normalize_prefetch(-1))
    assert dataset.pulled == 0


def test_prefetch_start_on_synthetic_does_not_materialize_the_iterator():
    dataset = SyntheticRequestDataset()
    prefetched = prefetch_requests(dataset, prefetch_count("start", startup_limit=2))
    assert dataset.pulled == 2
    assert not isinstance(prefetched, list)
    assert next(prefetched).nodes == (0,)
    assert next(prefetched).nodes == (0,)
    assert dataset.pulled == 2
    next_graph = next(prefetched)
    assert next_graph.nodes == (0,)
    assert dataset.pulled == 3

    finite = SyntheticRequestDataset(samples=2)
    assert finite.is_infinite() is False
    assert len(prefetch_requests(finite, "all")) == 2
    assert finite.pulled == 2


def test_constant_rampup_interval_does_not_change_poisson():
    clock = RateClock(2, "constant", 0, started_ns=0, rampup_duration=2)
    clock.next_ns = 0
    assert clock.interval_ns() == 2_000_000_000
    plain = [RateClock(100000, "poisson", 7).interval_ns() for _ in range(4)]
    ramped = [RateClock(100000, "poisson", 7, rampup_duration=10).interval_ns() for _ in range(4)]
    assert plain == ramped


def test_constant_step_preserves_rampup_duration():
    profile = GuidellmSweepProfile(5, "constant", 10.0, None, 42)
    steps = profile.strategies()
    synchronous = next(steps)
    assert synchronous.type_ == "synchronous"
    assert synchronous.rampup_duration == 0.0

    throughput = steps.send(SweepBenchmark(2.0, concurrency=2.0, latency=1.0))
    assert throughput.type_ == "throughput"
    assert throughput.rampup_duration == 10.0

    constant = steps.send(SweepBenchmark(10.0, concurrency=10.0, latency=1.0))
    assert constant.type_ == "constant"
    assert constant.rampup_duration == 10.0
    assert constant.rate == pytest.approx(2 + (10 - 2) / 3)


def test_poisson_sweep_step_keeps_zero_rampup():
    profile = GuidellmSweepProfile(5, "poisson", 10.0, 8, 7)
    steps = profile.strategies()
    next(steps)
    throughput = steps.send(SweepBenchmark(2.0))
    assert throughput.rampup_duration == 10.0
    poisson = steps.send(SweepBenchmark(10.0))
    assert poisson.type_ == "poisson"
    assert poisson.rampup_duration == 0.0
    assert poisson.random_seed == 7
    assert poisson.max_concurrency == 8


def _open_loop(**extra):
    settings = {
        "request_rate": 50,
        "max_pending_requests": 8,
        "max_concurrency": 2,
        "stop": {"session_count": 1},
        "on_exhausted": "error",
        "sweep": {
            "kind": "guidellm",
            "sweep_size": 3,
            "strategy_type": "constant",
            "rampup_duration": 10,
            "max_concurrency": 2,
        },
    }
    settings.update(extra)
    return _plugin("single-turn-open-loop", settings)


def test_executed_constant_plan_carries_rampup_and_poisson_plan_does_not():
    scheduler = _open_loop()
    profile = GuidellmSweepProfile(4, "constant", 10.0, 2, 0)
    steps = profile.strategies()
    next(steps)
    throughput = steps.send(SweepBenchmark(2.0))
    constant = steps.send(SweepBenchmark(8.0))
    throughput_plan = plan_for_step(scheduler, throughput)
    constant_plan = plan_for_step(scheduler, constant)
    assert throughput_plan.load_profile.rampup_duration == 10.0
    assert constant_plan.load_profile.rampup_duration == 10.0
    assert constant_plan.load_profile.arrival_distribution == "constant"

    poisson_profile = GuidellmSweepProfile(4, "poisson", 10.0, 2, 1)
    poisson_steps = poisson_profile.strategies()
    next(poisson_steps)
    poisson_steps.send(SweepBenchmark(2.0))
    poisson = poisson_steps.send(SweepBenchmark(8.0))
    poisson_plan = plan_for_step(scheduler, poisson)
    assert poisson.type_ == "poisson"
    assert poisson.rampup_duration == 0.0
    assert poisson_plan.load_profile.rampup_duration is None
    assert poisson_plan.load_profile.arrival_distribution == "poisson"
    assert poisson_plan.load_profile.ramp_duration_s is None


class _PullCount:
    def __init__(self):
        self.pulled = 0

    def is_infinite(self):
        return True

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.pulled += 1
        turn = type("Turn", (), {"causal": None})()
        return type("Session", (), {"turns": (turn,)})()


async def test_cycling_and_async_infinite_reject_all_before_iteration():
    with pytest.raises(ValueError, match="infinite dataset"):
        _plugin("single-turn-open-loop", {
            "request_rate": 5,
            "max_pending_requests": 4,
            "prefetch": "all",
            "stop": {"duration_s": 1},
            "on_exhausted": "cycle",
        })
    source = _PullCount()
    with pytest.raises(ValueError, match="infinite dataset"):
        await prefetch_sessions(source, "all")
    assert source.pulled == 0
    started = _PullCount()
    prefetched = await open_sessions(
        started,
        {"prefetch": "start", "stop": {"duration_s": 1}, "on_exhausted": "cycle"},
        type("Plan", (), {"load_profile": type("Profile", (), {
            "max_concurrency": 1, "target_concurrency": None,
        })()})(),
    )
    assert started.pulled == 1
    await anext(prefetched)
    assert started.pulled == 1


async def test_scheduler_prefetch_start_still_runs_the_finite_workload():
    plugin = _plugin("single-turn-open-loop", {
        "request_rate": 1000,
        "max_pending_requests": 8,
        "max_concurrency": 1,
        "prefetch": "start",
        "stop": {"session_count": 3},
        "on_exhausted": "error",
    })
    trials = _Trials(3)
    await plugin.schedule(trials, _ctx())
    assert trials.scheduling[-1].completed_sessions == 3
    parsed = validate({
        "request_rate": 5,
        "max_pending_requests": 4,
        "prefetch": "all",
        "stop": {"session_count": 1},
        "on_exhausted": "error",
    })
    assert parsed["prefetch"] == "all"


async def test_guidellm_sweep_runs_constant_steps_with_rampup():
    plugin = _open_loop(stop={"session_count": 1}, on_exhausted="error")
    trials = _Trials(1, delay=0.001)
    await plugin.schedule(trials, _ctx())
    carried = [plan.load_profile.rampup_duration for plan in trials.plans]
    assert carried[0] is None
    assert carried[1] == 10.0
    assert carried[2] == 10.0
    assert trials.plans[2].load_profile.arrival_distribution == "constant"
    assert all(
        plan.load_profile.arrival_distribution != "poisson" or plan.load_profile.rampup_duration is None
        for plan in trials.plans
    )
