"""Optional closed-loop plateau pressure on the shared scheduler."""

import asyncio
import math
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.context import SchedulerContext
from perf_benchmark.pipeline.contracts.facts import LoadProfile, ResourceLimits
from perf_benchmark.pipeline.contracts.scheduler import (
    SchedulingStopped,
    StopPlan,
    TrialExecution,
    TrialOutcome,
    TrialPlan,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.scheduling.mechanics import (
    SchedulerBase,
    StandardTurnStrategy,
    parse_common_settings,
    run_workload,
)
from perf_benchmark.plugins import create_registry
from perf_benchmark.runtime.cancellation import CancellationToken


def _ctx():
    return SchedulerContext(CancellationToken())


def _plugin(name, settings):
    plugin = create_registry().bind("scheduler", name, settings).plugin
    assert isinstance(plugin, SchedulerBase)
    return plugin


async def _sessions(count):
    for index in range(count):
        session = Session(
            id=f"s{index}",
            turns=[Turn(id=f"s{index}-t0", ordinal=0, request_payload_ref=PayloadRef(0, 1))],
        )
        session.link()
        yield session


class _Trials:
    def __init__(self, count):
        self.count = count
        self.plans = []
        self.scheduling = []

    @asynccontextmanager
    async def open(self, plan, strategy):
        self.plans.append(plan)

        class Runner:
            async def run(self, session, admission):
                return None

            async def cancel(self, session, reason):
                return None

            def record_queue(self, kind, value):
                return None

            def record_scheduling(self, fact):
                self_owner.scheduling.append(fact)

            async def worker_started(self, index):
                return None

            async def worker_stopped(self, index):
                return None

        self_owner = self
        execution = TrialExecution(_sessions(self.count), Runner())
        yield execution
        execution._outcome = TrialOutcome(
            str(len(self.plans)), "succeeded", self.scheduling[-1], ()
        )


def test_plateau_defaults_and_rejects_out_of_range_pressure():
    parsed = parse_common_settings(
        {"stop": {"duration_s": 30}, "on_exhausted": "cycle", "plateau": {}},
        allowed=set(),
    )
    assert parsed["plateau"] == {"min_ratio": 0.95, "pressure_s": 15.0}
    with pytest.raises(ValueError, match="pressure_s"):
        parse_common_settings({"plateau": {"pressure_s": 0.5}}, allowed=set())
    with pytest.raises(ValueError, match="pressure_s"):
        parse_common_settings({"plateau": {"pressure_s": 86401}}, allowed=set())
    with pytest.raises(ValueError, match="min_ratio"):
        parse_common_settings({"plateau": {"min_ratio": 0}}, allowed=set())
    with pytest.raises(ValueError, match="unknown plateau setting"):
        parse_common_settings({"plateau": {"hold_s": 15}}, allowed=set())
    with pytest.raises(ValueError, match="plateau must be an object"):
        parse_common_settings({"plateau": None}, allowed=set())


def test_closed_loop_plateau_uses_ceil_of_95_percent_concurrency():
    plugin = _plugin(
        "single-turn-closed-loop",
        {
            "max_concurrency": 10,
            "stop": {"duration_s": 60},
            "on_exhausted": "cycle",
            "plateau": {},
        },
    )
    plan = next(iter(plugin.trial_plans()))
    strategy = plugin.create_strategy(plan, 0, seed=0)
    assert strategy.plateau_threshold == math.ceil(10 * 0.95) == 10
    assert strategy.plateau_pressure_ns == 15_000_000_000


def test_open_loop_plateau_requires_target_concurrency():
    plugin = _plugin(
        "single-turn-open-loop",
        {
            "request_rate": 1,
            "max_pending_requests": 1,
            "max_concurrency": 2,
            "stop": {"duration_s": 30},
            "on_exhausted": "cycle",
            "plateau": {},
        },
    )
    plan = next(iter(plugin.trial_plans()))
    with pytest.raises(ValueError, match="target_concurrency"):
        plugin.create_strategy(plan, 0, seed=0)


def _plateau_strategy(now, *, duration_s=120.0, pressure_s=15.0, concurrency=2):
    settings = parse_common_settings(
        {
            "stop": {"duration_s": duration_s},
            "on_exhausted": "cycle",
            "plateau": {"min_ratio": 0.95, "pressure_s": pressure_s},
        },
        allowed=set(),
    )
    plan = TrialPlan(
        "plateau",
        StopPlan(duration_s=duration_s, on_exhausted="cycle"),
        ResourceLimits(concurrency, concurrency, concurrency),
        LoadProfile(
            "single-turn-closed-loop",
            target_concurrency=concurrency,
            max_active_sessions=concurrency,
            max_concurrency=concurrency,
        ),
    )
    return StandardTurnStrategy(settings, plan, now, seed=0, reuse_session_arrival=False)


def test_plateau_clock_starts_once_at_the_first_crossing(monkeypatch):
    from perf_benchmark.pipeline.scheduling import mechanics

    now = {"ns": 1_000_000_000}
    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now["ns"])
    strategy = _plateau_strategy(now["ns"])
    assert strategy.plateau_threshold == math.ceil(2 * 0.95) == 2
    strategy.note_inflight(1)
    assert strategy.plateau_reached_ns is None
    assert strategy.deadline_reason == "duration_elapsed"
    strategy.note_inflight(2)
    assert strategy.plateau_reached_ns == 1_000_000_000
    assert strategy.deadline_reason == "plateau_pressure_elapsed"
    assert strategy.deadline_ns == 1_000_000_000 + 15_000_000_000
    now["ns"] += 5_000_000_000
    strategy.note_inflight(0)
    strategy.note_inflight(2)
    assert strategy.plateau_reached_ns == 1_000_000_000


def test_shorter_stop_duration_remains_the_hard_cap(monkeypatch):
    from perf_benchmark.pipeline.scheduling import mechanics

    now = {"ns": 2_000_000_000}
    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now["ns"])
    strategy = _plateau_strategy(now["ns"], duration_s=1, pressure_s=15)
    strategy.note_inflight(2)
    assert strategy.deadline_reason == "duration_elapsed"
    assert strategy.deadline_ns == now["ns"] + 1_000_000_000


async def test_plateau_hold_stops_offering_before_the_dataset_ends(monkeypatch):
    from perf_benchmark.pipeline.scheduling import mechanics

    now = {"ns": 5_000_000_000}
    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now["ns"])
    plugin = _plugin(
        "single-turn-closed-loop",
        {
            "max_concurrency": 1,
            "stop": {"session_count": 20},
            "on_exhausted": "error",
            "plateau": {"min_ratio": 0.95, "pressure_s": 15},
        },
    )
    plan = next(iter(plugin.trial_plans()))
    strategy = plugin.create_strategy(plan, now["ns"], seed=0)

    async def run(session, admission):
        try:
            ticket = await strategy.attempts.offer()
        except SchedulingStopped:
            return None
        lease = await strategy.attempts.admit(ticket)
        now["ns"] += 16_000_000_000
        lease.release()

    facts = []
    runner = SimpleNamespace(
        run=run,
        cancel=lambda *args: asyncio.sleep(0),
        worker_started=lambda index: asyncio.sleep(0),
        worker_stopped=lambda index: asyncio.sleep(0),
        record_queue=lambda *args: None,
        record_scheduling=facts.append,
    )
    await run_workload(
        TrialExecution(_sessions(6), runner),
        strategy,
        plan,
        _ctx(),
        expected_turns=1,
    )
    fact = facts[0]
    assert fact.termination_reason == "plateau_pressure_elapsed"
    assert fact.demand_exhausted is False
    assert 1 <= fact.offered_sessions < 6
    assert fact.request_offering_finished_ns == strategy.deadline_ns


async def test_execute_plan_records_plateau_without_changing_unrelated_plans():
    plugin = _plugin(
        "single-turn-closed-loop",
        {
            "max_concurrency": 1,
            "stop": {"duration_s": 30},
            "on_exhausted": "cycle",
            "plateau": {},
        },
    )
    bare = next(iter(plugin.trial_plans()))
    assert plugin.create_strategy(bare, 0, seed=0).plateau_threshold == 1
    trials = _Trials(1)
    await plugin.execute_plan(bare, trials, _ctx())
    assert trials.plans[0] is bare
    assert trials.scheduling[0].termination_reason == "source_exhausted"
