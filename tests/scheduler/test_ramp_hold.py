"""Load timing and admission are verified independently of HTTP and databases."""

import asyncio
from dataclasses import replace

import pytest

from perf_benchmark.pipeline.contracts import RampHoldPlan, TrialSchedulingFact
from perf_benchmark.pipeline.scheduling import mechanics
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.metrics.standard.windows import hold_window


def _scheduler(**settings):
    return create_registry().bind("scheduler", "turn-closed-loop", {
        "max_concurrency": 4, "load": {"ramp_up_s": 3, "hold_s": 5},
        "on_exhausted": "cycle", **settings,
    }).plugin


@pytest.mark.parametrize("load", [None, {}, {"ramp_up_s": -1, "hold_s": 1},
    {"ramp_up_s": True, "hold_s": 1}, {"ramp_up_s": 1, "hold_s": float("inf")},
    {"ramp_up_s": 0, "hold_s": 0}, {"ramp_up_s": 1e-12, "hold_s": 1}])
def test_load_rejects_invalid_timing(load):
    with pytest.raises((ValueError, TypeError)):
        _scheduler(load=load)


def test_load_derives_duration_and_rejects_second_stop():
    scheduler = _scheduler()
    plan = scheduler.trial_plan(scheduler.settings)
    assert plan.stop.duration_s == 8
    assert plan.load_profile.load == RampHoldPlan(3, 5)
    with pytest.raises(ValueError, match="cannot be combined"):
        _scheduler(stop={"duration_s": 20})
    long = _scheduler(load={"ramp_up_s": 0, "hold_s": 604800})
    assert long.trial_plan(long.settings).stop.duration_s == 604800


async def test_short_requests_only_refill_current_permits(monkeypatch):
    now = 1_000_000_000
    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now)
    scheduler = _scheduler()
    plan = scheduler.trial_plan(scheduler.settings)
    strategy = scheduler.create_strategy(plan, now, seed=0)
    strategy.start_clock(now)
    leases = []
    pending = None
    try:
        for _ in range(5):
            ticket = await strategy.attempts.offer()
            lease = await strategy.attempts.admit(ticket)
            lease.release()
        leases.append(await strategy.attempts.admit(await strategy.attempts.offer()))
        pending = asyncio.create_task(strategy.attempts.admit(await strategy.attempts.offer()))
        await asyncio.sleep(0)
        assert not pending.done()  # A completion did not unlock all final slots.
        now += 2_000_000_000
        strategy.close_clock()
        strategy._grow_concurrency()  # One delayed wake coalesces both due increases.
        leases.append(await pending)
        leases.append(await strategy.attempts.admit(await strategy.attempts.offer()))
        assert strategy.ramp_opened == 3
        pending = asyncio.create_task(strategy.attempts.admit(await strategy.attempts.offer()))
        await asyncio.sleep(0)
        assert not pending.done()
        now += 1_000_000_000
        strategy.close_clock()
        strategy._grow_concurrency()
        leases.append(await pending)
        assert strategy.ramp_opened == 4
        assert strategy.ramp_handle is None
    finally:
        strategy.close_clock()
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        for lease in leases:
            lease.release()
            lease.release()
    assert strategy.attempts.admitted == strategy.attempts.completed


def test_hold_is_not_completed_by_a_long_drain():
    load = RampHoldPlan(1, 3)
    fact = TrialSchedulingFact(offering_started_ns=1_000_000_000,
        offering_stopped_ns=3_000_000_000, load_completed=False)
    window, diagnostics = hold_window(load, fact)
    assert window.unavailable_reason == "hold_incomplete"
    assert diagnostics["hold_observed_duration_s"] == 1
    window, _ = hold_window(load, replace(fact, offering_stopped_ns=7_000_000_000,
                                         load_completed=True))
    assert (window.start_ns, window.end_ns) == (2_000_000_000, 5_000_000_000)


@pytest.mark.parametrize("elapsed_s", [2, 5, 9])
async def test_cancel_while_producer_is_backpressured_keeps_elapsed_hold_and_stops_ramp(monkeypatch, elapsed_s):
    from tests.scheduler.test_load_models import _Trials, _ctx

    now = 1_000_000_000
    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now)
    scheduler = _scheduler(max_concurrency=2)
    plan = scheduler.trial_plan(scheduler.settings)
    strategy = scheduler.create_strategy(plan, now, seed=0)
    trials, ctx = _Trials(5), _ctx()
    blocked, release = asyncio.Event(), asyncio.Event()
    original_offer = strategy.offer_session
    offers = 0

    async def offer(session):
        nonlocal offers
        offers += 1
        if offers == 5:
            blocked.set()
        return await original_offer(session)

    strategy.offer_session = offer
    async with trials.open(plan, strategy) as execution:
        async def slow_run(session, admission):
            await release.wait()
        execution.runner.run = slow_run
        task = asyncio.create_task(mechanics.run_workload(execution, strategy, plan, ctx, expected_turns=1))
        try:
            await asyncio.wait_for(blocked.wait(), 1)
            now += elapsed_s * 1_000_000_000
            ctx.cancellation.cancel("user_stop")
            for _ in range(5):
                await asyncio.sleep(0)
            assert strategy.ramp_handle is None
        finally:
            release.set()
            await asyncio.wait_for(task, 1)
    recorded, = trials.scheduling
    assert recorded.termination_reason == "user_stop"
    assert recorded.load_completed is (elapsed_s >= 8)
    assert hold_window(plan.load_profile.load, recorded)[0].available is (elapsed_s >= 8)


@pytest.mark.parametrize("cancel_mode", ["token", "task", "task_twice"])
async def test_early_cancel_does_not_gain_hold_coverage_from_slow_iterator_cleanup(monkeypatch, cancel_mode):
    from tests.scheduler.test_load_models import _Trials, _ctx

    now = 1_000_000_000
    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now)
    scheduler = _scheduler(max_concurrency=2)
    plan = scheduler.trial_plan(scheduler.settings)
    strategy = scheduler.create_strategy(plan, now, seed=0)
    trials, ctx = _Trials(1, delay=0), _ctx()
    waiting = asyncio.Event()
    cleanup_started, release_cleanup = asyncio.Event(), asyncio.Event()
    async with trials.open(plan, strategy) as execution:
        original = execution.sessions
        async def slow_source():
            nonlocal now
            yield await anext(original)
            waiting.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                now += 20_000_000_000
                if cancel_mode == "task_twice":
                    cleanup_started.set()
                    await release_cleanup.wait()
                raise
            finally:
                await original.aclose()
        execution.sessions = slow_source()
        task = asyncio.create_task(mechanics.run_workload(execution, strategy, plan, ctx, expected_turns=1))
        await asyncio.wait_for(waiting.wait(), 1)
        now += 1_000_000_000
        if cancel_mode == "token":
            ctx.cancellation.cancel("user_stop")
            await asyncio.wait_for(task, 1)
        else:
            task.cancel()
            if cancel_mode == "task_twice":
                await asyncio.wait_for(cleanup_started.wait(), 1)
                task.cancel()
                release_cleanup.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
    recorded, = trials.scheduling
    assert recorded.offering_stopped_ns == 2_000_000_000
    assert recorded.load_completed is False
    assert not hold_window(plan.load_profile.load, recorded)[0].available
    assert strategy.ramp_handle is None


def test_capacity_search_normalizes_hold_and_rejects_another_window():
    settings = {
        "load": {"ramp_up_s": 1, "hold_s": 2}, "on_exhausted": "cycle",
        "sweep": {"axis": "max_concurrency", "search": {
            "min": 1, "max": 8, "initial": 2, "resolution": 1, "max_trials": 9, "timeout_s": 100},
            "slo": {"rules": [{"metric": "ttft", "statistic": "p99", "op": "le", "value": "1s"}]}},
    }
    plugin = create_registry().bind("scheduler", "turn-closed-loop", settings).plugin
    assert plugin.settings["sweep"]["slo"]["window"] == "hold"
    settings["sweep"]["slo"]["window"] = "overall"
    with pytest.raises(ValueError, match="requires the hold window"):
        create_registry().bind("scheduler", "turn-closed-loop", settings)


def test_load_checks_metrics_capability_before_resources_are_opened():
    from perf_benchmark.pipeline.contracts import MetricsCapabilities
    class Metrics:
        def describe(self):
            return MetricsCapabilities((), ("overall",))
    with pytest.raises(ValueError, match="hold window"):
        _scheduler().validate_metrics(Metrics())


@pytest.mark.parametrize("mode", ["trace-timeline", "trace-causal"])
def test_source_trace_cannot_be_reshaped_with_load(mode):
    with pytest.raises(ValueError):
        create_registry().bind("scheduler", mode, {
            "load": {"ramp_up_s": 1, "hold_s": 2}, "on_exhausted": "cycle",
            "max_concurrency": 2, "max_pending_requests": 8, "max_active_sessions": 2,
        })


async def test_zero_rate_origin_and_sparse_arrival_own_the_whole_load_interval(monkeypatch):
    now = 0
    async def sleep(delay):
        nonlocal now
        now += round(delay * 1e9)
    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now)
    monkeypatch.setattr(mechanics.asyncio, "sleep", sleep)
    clock = mechanics.RateClock(10, "constant", 0, started_ns=0, ramp_up_s=2)
    first = await clock.arrive(4_000_000_000)
    assert first.target_ns == pytest.approx((.4 ** .5) * 1e9, abs=1)
    assert first.target_ns > 0
    now = 0
    sparse = mechanics.RateClock(.0001, "constant", 0, started_ns=0, ramp_up_s=2)
    from perf_benchmark.pipeline.contracts import SchedulingStopped
    with pytest.raises(SchedulingStopped):
        await sparse.arrive(4_000_000_000)
    assert now == 4_000_000_000
