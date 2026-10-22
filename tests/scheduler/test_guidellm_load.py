"""GuideLLM prefetch and sweep over the common load implementation."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest

from perf_benchmark.pipeline.scheduling.mechanics import RateClock
from perf_benchmark.pipeline.contracts.results import MetricPoint
from perf_benchmark.pipeline.contracts.metrics import MetricCapability, MetricsCapabilities
from perf_benchmark.plugins.scheduler.turn_open_loop import validate
from perf_benchmark.plugins.scheduler.turn_open_loop.guidellm import (
    GuidellmSweepProfile,
    RequestGraph,
    SweepBenchmark,
    SweepStrategy,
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


@pytest.mark.parametrize("distribution", ["constant", "poisson", "gamma"])
def test_ramp_changes_all_arrival_distributions(distribution):
    plain = RateClock(100, distribution, 7, started_ns=0)
    ramped = RateClock(100, distribution, 7, started_ns=0, ramp_up_s=10)
    assert ramped.interval_ns() > plain.interval_ns()


def test_constant_step_interpolates_successful_throughput():
    profile = GuidellmSweepProfile(5, "constant", None, 42)
    steps = profile.strategies()
    synchronous = next(steps)
    assert synchronous.type_ == "synchronous"

    throughput = steps.send(SweepBenchmark(2.0, concurrency=2.0, latency=1.0))
    assert throughput.type_ == "throughput"

    constant = steps.send(SweepBenchmark(10.0, concurrency=10.0, latency=1.0))
    assert constant.type_ == "constant"
    assert constant.rate == pytest.approx(2 + (10 - 2) / 3)


def test_poisson_sweep_step_preserves_seed_and_concurrency():
    profile = GuidellmSweepProfile(5, "poisson", 8, 7)
    steps = profile.strategies()
    next(steps)
    steps.send(SweepBenchmark(2.0))
    poisson = steps.send(SweepBenchmark(10.0))
    assert poisson.type_ == "poisson"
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
            "max_concurrency": 2,
        },
    }
    settings.update(extra)
    if "load" in extra:
        settings.pop("stop", None)
    return _plugin("turn-open-loop", settings)


@pytest.mark.parametrize("kind", ["synchronous", "throughput", "constant", "poisson"])
def test_every_step_consumes_the_same_load_plan(kind):
    scheduler = _open_loop(load={"ramp_up_s": 10, "hold_s": 20})
    step = SweepStrategy(kind, rate=4 if kind in {"constant", "poisson"} else None, max_concurrency=2)
    plan = plan_for_step(scheduler, step)
    assert plan.load_profile.load.ramp_up_s == 10
    assert plan.load_profile.load.hold_s == 20
    assert plan.stop.duration_s == 30
    if kind in {"constant", "poisson"}:
        assert plan.load_profile.arrival_distribution == kind


def test_guidellm_load_requires_a_bounded_throughput_baseline():
    with pytest.raises(ValueError, match="max_concurrency"):
        _plugin("turn-open-loop", {
            "request_rate": 50,
            "max_pending_requests": 8,
            "load": {"ramp_up_s": 1, "hold_s": 2},
            "on_exhausted": "cycle",
            "sweep": {"kind": "guidellm", "sweep_size": 3, "strategy_type": "constant"},
        })


@pytest.mark.parametrize("kind,concurrency", [("synchronous", 1), ("throughput", 2)])
async def test_guidellm_baselines_fill_concurrency_without_initial_rate_limit(kind, concurrency):
    scheduler = _open_loop(request_rate=0.001, stop={"session_count": 8})
    plan = plan_for_step(scheduler, SweepStrategy(kind, max_concurrency=2))
    trials = _Trials(8, delay=0.01, execute_attempts=True)
    await asyncio.wait_for(scheduler.execute_plan(plan, trials, _ctx()), 1)
    assert trials.scheduling[-1].completed_attempts == 8
    assert trials.maximum == concurrency
    assert plan.load_profile.target_session_rate is None
    assert plan.load_profile.target_request_rate is None
    assert plan.load_profile.target_concurrency == concurrency
    assert plan.resources.ready_capacity == concurrency


async def test_guidellm_uses_common_concurrency_ramp():
    scheduler = _open_loop(load={"ramp_up_s": 2, "hold_s": 1})
    plan = plan_for_step(scheduler, SweepStrategy("throughput", max_concurrency=2))
    strategy = scheduler.create_strategy(plan, 0, seed=0)
    from perf_benchmark.pipeline.scheduling.mechanics import StandardTurnStrategy
    assert type(strategy) is StandardTurnStrategy
    assert plan.load_profile.target_concurrency == 2


async def test_guidellm_throughput_without_concurrency_limit_does_not_apply_startup_ramp():
    scheduler = _open_loop(request_rate=0.001, max_concurrency=None, stop={"session_count": 3})
    plan = plan_for_step(scheduler, SweepStrategy("throughput"))
    trials = _Trials(3, delay=0.01, execute_attempts=True)
    await asyncio.wait_for(scheduler.execute_plan(plan, trials, _ctx()), 1)
    assert trials.maximum == 3
    assert trials.scheduling[-1].completed_attempts == 3


async def test_guidellm_load_can_be_cancelled_without_starting_another_trial():
    scheduler = _open_loop(request_rate=0.001, load={"ramp_up_s": 60, "hold_s": 1})
    plan = plan_for_step(scheduler, SweepStrategy("throughput", max_concurrency=2))
    trials, ctx = _Trials(10000), _ctx()
    task = asyncio.create_task(scheduler.execute_plan(plan, trials, ctx))
    try:
        async with asyncio.timeout(1):
            while not trials.session_admissions:
                await asyncio.sleep(0)
        ctx.cancellation.cancel("user_stop")
        await asyncio.wait_for(task, 1)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert trials.scheduling[-1].offered_sessions > 0
    assert trials.scheduling[-1].load_completed is False
    assert trials.scheduling[-1].termination_reason == "user_stop"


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
        _plugin("turn-open-loop", {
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
    plugin = _plugin("turn-open-loop", {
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


class _GuidellmTrials(_Trials):
    def __init__(self, *args, rates=(2.0, 10.0, 10.0), status="succeeded", **kwargs):
        super().__init__(*args, **kwargs)
        self.rates, self.status = rates, status

    @asynccontextmanager
    async def open(self, plan, strategy):
        async with super().open(plan, strategy) as execution:
            yield execution
        outcome = execution.outcome
        rate = self.rates[min(len(self.plans), len(self.rates)) - 1]
        point = MetricPoint("trial", outcome.trial_id, "overall", "workload_rps", "value", rate,
                            "req/s", "test", "available" if rate is not None else "unavailable",
                            None if rate is not None else "no_samples", "measurement")
        execution._outcome = replace(outcome, status=self.status, points=(
            replace(point, scope_id="other-trial", value=999),
            replace(point, window="steady", value=888),
            point,
        ))


async def test_guidellm_sweep_uses_committed_successful_rates_for_failed_trials():
    scheduler = _open_loop(sweep={"kind": "guidellm", "sweep_size": 4,
                                  "strategy_type": "constant"})
    trials = _GuidellmTrials(1, rates=(1.0, 7.0, 4.0, 7.0), status="failed")
    await scheduler.schedule(trials, _ctx())
    assert [plan.load_profile.target_request_rate for plan in trials.plans[2:]] == [4.0, 7.0]


async def test_guidellm_sweep_aborts_after_two_zero_successful_probes():
    trials = _GuidellmTrials(1, rates=(0.0, 0.0), status="failed")
    with pytest.raises(RuntimeError, match="Were there any successful requests"):
        await _open_loop().schedule(trials, _ctx())
    assert len(trials.plans) == 2


async def test_guidellm_sweep_rejects_unavailable_throughput_instead_of_inventing_rate():
    trials = _GuidellmTrials(1, rates=(None,))
    with pytest.raises(ValueError, match="workload_rps"):
        await _open_loop().schedule(trials, _ctx())
    assert len(trials.plans) == 1


@pytest.mark.parametrize("rate", [-1.0, float("nan"), float("inf"), True])
async def test_guidellm_sweep_rejects_invalid_successful_throughput(rate):
    trials = _GuidellmTrials(1, rates=(rate,))
    with pytest.raises(ValueError, match="workload_rps"):
        await _open_loop().schedule(trials, _ctx())
    assert len(trials.plans) == 1


async def test_guidellm_sweep_stops_after_cancelled_trial_without_needing_metrics():
    trials = _GuidellmTrials(1, rates=(None,), status="cancelled")
    await _open_loop().schedule(trials, _ctx())
    assert len(trials.plans) == 1


@pytest.mark.parametrize("capabilities", [
    MetricsCapabilities((), ("overall",)),
    MetricsCapabilities((MetricCapability("workload_rps", "req/s", ("value",)),), ("steady",)),
    MetricsCapabilities((MetricCapability("workload_rps", "ms", ("value",)),), ("overall",)),
    MetricsCapabilities((MetricCapability("workload_rps", "req/s", ("am",)),), ("overall",)),
])
def test_guidellm_requires_successful_throughput_capability_before_execution(capabilities):
    class Metrics:
        def describe(self):
            return capabilities

    with pytest.raises(ValueError, match="workload_rps"):
        _open_loop().validate_metrics(Metrics())


async def test_guidellm_sweep_keeps_fixed_workloads_without_load():
    plugin = _open_loop(stop={"session_count": 1}, on_exhausted="error")
    trials = _GuidellmTrials(1, delay=0.001)
    await plugin.schedule(trials, _ctx())
    assert len(trials.plans) == 3
    assert all(plan.load_profile.load is None for plan in trials.plans)
    assert trials.plans[2].load_profile.arrival_distribution == "constant"
