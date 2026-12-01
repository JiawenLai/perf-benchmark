import asyncio
from contextlib import asynccontextmanager
from time import perf_counter_ns
from weakref import WeakSet

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.context import SchedulerContext
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile,
    ResourceLimits,
    TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.scheduler import StopPlan, TrialExecution, TrialPlan, TrialOutcome
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.scheduling.mechanics import (
    BoundedAttemptGate,
    RateClock,
    SchedulerOverloaded,
    StandardTurnStrategy,
    SchedulerBase,
    parse_common_settings,
    run_workload,
)
from perf_benchmark.plugins import create_registry
from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.runtime.cancellation import CancellationToken


async def _sessions(count, turns=1):
    for index in range(count):
        session = Session(
            id=f"s{index}",
            turns=[
                Turn(
                    id=f"s{index}-t{turn}",
                    ordinal=turn,
                    request_payload_ref=PayloadRef(0, 1),
                )
                for turn in range(turns)
            ],
        )
        session.link()
        yield session


class _Trials:
    def __init__(self, count, turns=1, delay=0.001, execute_attempts=False):
        self.count, self.turns, self.delay = count, turns, delay
        self.execute_attempts = execute_attempts
        self.plans, self.active, self.maximum = [], 0, 0
        self.scheduling = []
        self.session_admissions, self.attempt_admissions = [], []

    @asynccontextmanager
    async def open(self, plan, strategy):
        self.plans.append(plan)
        owner = self

        class Runner:
            async def run(self, session, admission):
                session.measurements.target_ns = admission.target_ns
                session.measurements.offered_ns = admission.offered_ns
                owner.session_admissions.append(admission)
                owner.active += 1
                owner.maximum = max(owner.maximum, owner.active)
                if owner.execute_attempts:
                    for _ in session.turns:
                        ticket = await strategy.attempts.offer()
                        lease = await strategy.attempts.admit(ticket)
                        owner.attempt_admissions.append(lease)
                        lease.release()
                await asyncio.sleep(owner.delay)
                owner.active -= 1

            async def cancel(self, session, reason):
                pass

            def record_queue(self, kind, value):
                pass

            def record_load_started(self, started_ns):
                owner.load_started_ns = started_ns

            def record_scheduling(self, fact):
                owner.scheduling.append(fact)

            async def worker_started(self, index):
                pass

            async def worker_stopped(self, index):
                pass

        count = self.count if self.count is not None else plan.stop.session_count
        execution = TrialExecution(_sessions(count, self.turns), Runner())
        yield execution
        execution._outcome = TrialOutcome(str(len(self.plans)), "succeeded", self.scheduling[-1], ())

    async def record_sweep(self, record):
        pass


def _ctx():
    return SchedulerContext(CancellationToken())


def _plugin(name, settings):
    plugin = create_registry().bind("scheduler", name, settings).plugin
    assert isinstance(plugin, SchedulerBase)
    return plugin


async def test_turn_closed_loop_merges_serial_sweep():
    settings = {
        "sweep": {"axis": "max_concurrency", "values": [1, 3]},
        "repetitions": 2,
        "stop": {"session_count": 4},
        "on_exhausted": "error",
    }
    trials = _Trials(4)
    await _plugin("turn-closed-loop", settings).schedule(trials, _ctx())

    assert [plan.repetition.index for plan in trials.plans] == [1, 2, 1, 2]
    assert [plan.load_profile.max_concurrency for plan in trials.plans] == [1, 1, 3, 3]
    assert all(fact.completed_sessions == 4 for fact in trials.scheduling)


@pytest.mark.parametrize("count,expected", [(3, [3, 3, 3]), ([3, 2, 1], [3, 2, 1]),
                                             ({"per_concurrency": 2}, [4, 2, 8])])
async def test_session_counts_follow_concurrency_in_declared_order(count, expected):
    settings = {"sweep": {"axis": "max_concurrency", "values": [2, 1, 4]}, "repetitions": 2,
                "stop": {"session_count": count}, "on_exhausted": "cycle"}
    trials = _Trials(1)
    await _plugin("turn-closed-loop", settings).schedule(trials, _ctx())
    assert [p.stop.session_count for p in trials.plans] == [n for n in expected for _ in range(2)]


async def test_request_rate_sweep_replays_seeded_arrivals_and_paired_session_counts():
    settings = {"sweep": {"axis": "request_rate", "values": [3000.5, 1200.25]}, "repetitions": 1,
                "arrival_distribution": "poisson", "max_pending_requests": 8,
                "stop": {"session_count": [5, 3]}, "on_exhausted": "error"}
    intervals = []
    for seed in (2048, 2048, 0):
        trials = _Trials(None, delay=0)
        await _plugin("turn-open-loop", settings).schedule(trials, SchedulerContext(CancellationToken(), seed=seed))
        assert [p.load_profile.target_request_rate for p in trials.plans] == [3000.5, 1200.25]
        assert [p.stop.session_count for p in trials.plans] == [5, 3]
        assert [fact.completed_sessions for fact in trials.scheduling] == [5, 3]
        targets = [item.target_ns for item in trials.session_admissions[:5]]
        intervals.append([target - targets[0] for target in targets])
    assert intervals[0] == intervals[1] and intervals[0] != intervals[2]


async def test_session_sweep_pairs_concurrency_with_active_limits_and_counts():
    settings = {"sweep": {"axis": "max_concurrency", "values": [4, 1]}, "repetitions": 2,
                "max_active_sessions": [5, 2], "stop": {"session_count": [8, 3]}, "on_exhausted": "error"}
    trials = _Trials(None, turns=2, delay=0)
    await _plugin("session-closed-loop", settings).schedule(trials, _ctx())
    assert [(p.load_profile.max_concurrency, p.load_profile.max_active_sessions, p.stop.session_count)
            for p in trials.plans] == [(4, 5, 8), (4, 5, 8), (1, 2, 3), (1, 2, 3)]
    for invalid in ([3, 10], [4], [4, True]):
        with pytest.raises(ValueError):
            _plugin("session-closed-loop", settings | {"max_active_sessions": invalid})


@pytest.mark.parametrize("count", [[1], [True, 2], [1, 0], {"per_concurrency": -3},
                                   {"per_concurrency": 2, "fixed": 3}])
def test_invalid_sweep_session_counts_are_rejected_at_binding(count):
    with pytest.raises(ValueError):
        _plugin("turn-closed-loop", {"sweep": {"axis": "max_concurrency", "values": [1, 2]},
                                     "stop": {"session_count": count}, "on_exhausted": "cycle"})


@pytest.mark.parametrize("turns", [1, 2, 7])
async def test_session_closed_loop_separates_active_sessions_from_attempt_limit(turns):
    settings = {
        "max_active_sessions": 100,
        "max_concurrency": 10,
        "stop": {"session_count": 100},
        "on_exhausted": "error",
    }
    trials = _Trials(100, turns=turns, delay=0.01)
    await _plugin("session-closed-loop", settings).schedule(trials, _ctx())

    assert trials.maximum == 100
    assert trials.plans[0].load_profile.max_active_sessions == 100
    assert trials.plans[0].load_profile.max_concurrency == 10


@pytest.mark.parametrize("turns", [2, 5])
async def test_session_open_loop_schedules_both_rates_and_reports_final_fact(turns):
    settings = {
        "session_rate": 200,
        "request_rate": 100,
        "max_active_sessions": 1,
        "max_concurrency": 1,
        "max_pending_sessions": 4,
        "max_pending_requests": 4,
        "stop": {"session_count": 3},
        "on_exhausted": "error",
    }
    trials = _Trials(3, turns=turns, delay=0, execute_attempts=True)

    await _plugin("session-open-loop", settings).schedule(trials, _ctx())

    (plan,) = trials.plans
    assert plan.load_profile.target_session_rate == 200
    assert plan.load_profile.target_request_rate == 100
    assert [
        right.target_ns - left.target_ns
        for left, right in zip(trials.session_admissions, trials.session_admissions[1:])
    ] == [5_000_000, 5_000_000]
    assert [
        second.target_ns - first.target_ns
        for first, second in zip(
            trials.attempt_admissions[::turns], trials.attempt_admissions[1::turns]
        )
    ] == [10_000_000] * 3

    (fact,) = trials.scheduling
    assert isinstance(fact, TrialSchedulingFact)
    assert (
        fact.offered_sessions,
        fact.admitted_sessions,
        fact.completed_sessions,
    ) == (3, 3, 3)
    assert (
        fact.offered_attempts,
        fact.admitted_attempts,
        fact.completed_attempts,
    ) == (3 * turns, 3 * turns, 3 * turns)
    assert fact.demand_exhausted is True
    assert fact.demand_limited is True
    assert fact.termination_reason == "session_count_reached"


def test_registry_exposes_explicit_scheduler_plugins():
    assert create_registry().names("scheduler") == (
        "agentx-replay",
        "session-closed-loop",
        "session-open-loop",
        "trace-causal",
        "trace-timeline",
        "turn-closed-loop",
        "turn-open-loop",
    )


@pytest.mark.parametrize("name,settings,turns", [
    ("turn-closed-loop", {"max_concurrency": 1}, 2),
    ("turn-open-loop", {"request_rate": 10, "max_pending_requests": 2}, 3),
    ("session-closed-loop", {"max_active_sessions": 1, "max_concurrency": 1}, 0),
    ("session-open-loop", {"session_rate": 10, "request_rate": 10,
                              "max_pending_sessions": 2, "max_pending_requests": 2}, 0),
])
async def test_schedulers_reject_invalid_session_shapes(name, settings, turns):
    with pytest.raises(ValueError, match="received a Session"):
        await _plugin(name, settings).schedule(_Trials(1, turns=turns), _ctx())


@pytest.mark.parametrize(
    "name,settings",
    [
        ("turn-closed-loop", {"max_concurrency": 1}),
        ("turn-open-loop", {"request_rate": 1, "max_pending_requests": 1}),
        ("session-closed-loop", {"max_active_sessions": 2, "max_concurrency": 1}),
        (
            "session-open-loop",
            {
                "session_rate": 1,
                "request_rate": 1,
                "max_pending_sessions": 1,
                "max_pending_requests": 1,
            },
        ),
    ],
)
def test_all_scheduler_plugins_allow_selector_sized_default_stop(name, settings):
    binding = create_registry().bind("scheduler", name, settings)
    assert isinstance(binding.plugin, SchedulerBase)
    assert tuple(binding.plugin.trial_plans())[0].stop == StopPlan()


@pytest.mark.parametrize(
    "name,settings,message",
    [
        (
            "turn-closed-loop",
            {"max_concurrency": 1, "on_exhausted": "cycle"},
            "explicit stop",
        ),
        (
            "turn-open-loop",
            {
                "request_rate": 1,
                "max_pending_requests": 1,
                "stop": {"session_count": 1},
                "on_exhausted": "error",
                "max_concurrency": 0,
            },
            "max_concurrency",
        ),
        (
            "session-closed-loop",
            {
                "max_active_sessions": 2,
                "max_concurrency": 3,
                "stop": {"session_count": 1},
                "on_exhausted": "error",
            },
            "greater",
        ),
        (
            "session-open-loop",
            {
                "session_rate": 1,
                "request_rate": 1,
                "max_pending_sessions": 1,
                "max_pending_requests": 1,
                "stop": {"session_count": 1, "duration_s": 1},
                "on_exhausted": "cycle",
            },
            "exactly one",
        ),
        (
            "turn-closed-loop",
            {"max_concurrency": 1, "mystery": True},
            "unknown scheduler settings",
        ),
    ],
)
def test_configuration_is_strict(name, settings, message):
    with pytest.raises(ValueError, match=message):
        create_registry().bind("scheduler", name, settings)


async def test_attempt_gate_is_fifo_and_concurrency_is_optional():
    gate = BoundedAttemptGate(2, 1, None, None)
    first, second = await gate.offer(), await gate.offer()
    lease = await gate.admit(first)
    waiting = asyncio.create_task(gate.admit(second))
    await asyncio.sleep(0)
    assert not waiting.done()
    lease.release()
    second_lease = await waiting
    assert first.offered_ns <= second.offered_ns <= second_lease.admitted_ns
    second_lease.release()

    unbounded = BoundedAttemptGate(1, None, None, None)
    ticket = await unbounded.offer()
    assert (await unbounded.admit(ticket)).semaphore is None


async def test_pending_overflow_stops_arrivals_but_keeps_accepted_ticket():
    gate = BoundedAttemptGate(1, 1, None, None)
    accepted = await gate.offer()
    with pytest.raises(Exception, match="attempt_pending_overflow"):
        await gate.offer()
    assert isinstance(gate.failure, SchedulerOverloaded)
    lease = await gate.admit(accepted)
    lease.release()


async def test_rate_clock_preserves_absolute_targets_when_late():
    clock = RateClock(1000, "constant", 0)
    first = await clock.arrive(None)
    second = await clock.arrive(None)
    assert second.target_ns - first.target_ns == 1_000_000
    clock.next_ns = target = perf_counter_ns() - 10_000_000
    late = await clock.arrive(None)
    assert late.target_ns == target
    assert late.offered_ns > late.target_ns
    assert clock.next_ns == target + 1_000_000
    assert clock.late_arrivals >= 1


async def test_rate_clock_rechecks_target_after_early_timer_wakeup(monkeypatch):
    from perf_benchmark.pipeline.scheduling import mechanics

    now, waits = 0, []

    async def sleep(delay):
        nonlocal now
        waits.append(delay)
        now += 750_000 if len(waits) == 1 else round(delay * 1e9)

    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now)
    monkeypatch.setattr(mechanics.asyncio, "sleep", sleep)
    clock = RateClock(1000, "constant", 0, started_ns=1_000_000)
    arrival = await clock.arrive(None)
    assert arrival.target_ns == 1_000_000
    assert arrival.offered_ns >= arrival.target_ns
    assert len(waits) == 2 and min(waits) >= .001
    assert clock.next_ns == 2_000_000


async def test_rate_clock_stops_if_deadline_passes_during_timer_wait(monkeypatch):
    from perf_benchmark.pipeline.scheduling import mechanics
    from perf_benchmark.pipeline.contracts.scheduler import SchedulingStopped

    now = 0

    async def sleep(delay):
        nonlocal now
        now += round(delay * 1e9)

    monkeypatch.setattr(mechanics, "perf_counter_ns", lambda: now)
    monkeypatch.setattr(mechanics.asyncio, "sleep", sleep)
    clock = RateClock(1000, "constant", 0, started_ns=500_000)
    with pytest.raises(SchedulingStopped, match="duration_elapsed"):
        await clock.arrive(800_000)
    assert clock.next_ns == 500_000


async def test_poisson_seed_reproduces_intervals():
    left, right = RateClock(100000, "poisson", 7), RateClock(100000, "poisson", 7)
    assert [left.interval_ns() for _ in range(4)] == [right.interval_ns() for _ in range(4)]


async def test_duration_stops_retry_at_deadline_without_discarding_failed_attempt():
    settings = {
        "retry": {"max_attempts": 2, "delay_s": 60},
        "control": {},
        "continue_on_cancel": False,
        "retain_partial": False,
    }
    plan = TrialPlan(
        "duration",
        StopPlan(duration_s=0.01),
        ResourceLimits(1, 1, 1),
        LoadProfile(
            "session-closed-loop",
            target_concurrency=1,
            max_active_sessions=1,
            max_concurrency=1,
        ),
    )
    strategy = StandardTurnStrategy(
        parse_common_settings(settings, allowed=set()), plan, perf_counter_ns(),
        seed=0, reuse_session_arrival=False,
    )
    failed = AttemptResult("turn", 1, status="failed", retryable=True, recoverable=True)

    class Control:
        stop_reason = None
        session_ordinal = 0

        async def send(self):
            return failed

        async def retry(self, delay):
            raise AssertionError("retry must not be offered after the duration deadline")

    control = Control()
    assert await strategy.run_turn(Turn(request_payload_ref=PayloadRef(0, 0), id="turn-fixture-365"), control) is failed
    assert control.stop_reason == "duration_elapsed"


@pytest.mark.parametrize("mode", ["turn-open-loop", "external-bursty-model"])
@pytest.mark.parametrize("reuse", [False, True])
async def test_arrival_reuse_is_explicit_policy_independent_of_mode(mode, reuse):
    plan = TrialPlan("custom", StopPlan(session_count=1), ResourceLimits(2, 2, 2),
                     LoadProfile(mode, target_session_rate=10, target_request_rate=20, max_concurrency=1))
    strategy = StandardTurnStrategy({}, plan, perf_counter_ns(), seed=0, reuse_session_arrival=reuse)
    assert (strategy.attempts.clock is strategy.session_clock) is reuse
    arrival = await strategy.offer_session(Session(turns=[], id="session-fixture-376"))
    ticket = await strategy.attempts.offer(arrival)
    lease = await strategy.attempts.admit(ticket)
    assert lease.target_ns == arrival.target_ns
    # Independent clocks share the Trial origin but advance at different rates.
    assert strategy.attempts.clock is not None and strategy.session_clock is not None
    assert strategy.attempts.clock.next_ns is not None and strategy.session_clock.next_ns is not None
    assert strategy.attempts.clock.next_ns - strategy.session_clock.next_ns == (0 if reuse else -50_000_000)
    lease.release()


async def test_scheduler_base_uses_plugin_strategy_factory():
    from dataclasses import replace

    original = _plugin("turn-closed-loop", {"max_concurrency": 1, "stop": {"session_count": 2}, "on_exhausted": "error"})
    plan = replace(next(iter(original.trial_plans())), load_profile=LoadProfile(
        "external-model", max_active_sessions=1, max_concurrency=1, target_concurrency=1))
    selected = []

    class CustomStrategy(StandardTurnStrategy):
        async def offer_session(self, session):
            selected.append("offered")
            return await super().offer_session(session)

    class CustomScheduler(SchedulerBase):
        expected_turns = 1

        def trial_plans(self):
            yield plan

        def create_strategy(self, plan, started_ns, *, seed):
            assert plan.load_profile.mode == "external-model"
            selected.append("created")
            return CustomStrategy(self.settings, plan, started_ns, seed=seed, reuse_session_arrival=False)

    trials = _Trials(2)
    await CustomScheduler(original.settings).schedule(trials, _ctx())
    assert selected == ["created", "offered", "offered"]
    assert trials.scheduling[0].completed_sessions == 2


def test_gamma_arrivals_have_seeded_unscaled_intervals():
    import random
    generator = random.Random(7)
    clock = RateClock(100, "gamma", 7, gamma_shape=0.3)
    assert [clock.interval_ns() for _ in range(20)] == [
        max(1, int(generator.gammavariate(0.3, 1 / 30) * 1e9)) for _ in range(20)
    ]


@pytest.mark.parametrize("duration", [0.2, 2.0, 10.0])
def test_linear_ramp_integrates_from_zero_to_target(duration):
    clock = RateClock(10, "constant", 0, started_ns=0, ramp_up_s=duration)
    for _ in range(100):
        start = clock.next_ns / 1e9
        interval = clock.interval_ns()
        finish = start + interval / 1e9
        def integral(t):
            return t*t/(2*duration) if t < duration else t-duration/2
        assert integral(finish) - integral(start) == pytest.approx(0.1, abs=4e-9)
        clock.next_ns += interval


async def test_cancellation_interrupts_long_arrival_wait_without_admission():
    token = CancellationToken()
    trial = _Trials(10, delay=0)
    scheduler = _plugin('turn-open-loop', {
        'request_rate': 0.001, 'max_concurrency': 1, 'max_pending_requests': 1,
    })
    task = asyncio.create_task(scheduler.schedule(trial, SchedulerContext(token)))
    while not trial.session_admissions:
        await asyncio.sleep(0)
    token.cancel('user_stop')
    await asyncio.wait_for(task, 1)
    assert trial.scheduling[0].offered_sessions == 1
    assert trial.scheduling[0].termination_reason == 'user_stop'


class _TrackedEvent(asyncio.Event):
    def __init__(self):
        super().__init__()
        self.calls = self.active = 0

    async def wait(self):
        self.calls += 1
        self.active += 1
        try:
            return await super().wait()
        finally:
            self.active -= 1


async def test_unbounded_workload_releases_completed_session_tasks_during_offering():
    count = 300
    trial = _Trials(count)
    scheduler = _plugin("turn-open-loop", {"request_rate": 1e9, "max_pending_requests": 2})
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    completed = asyncio.Event()
    tasks = WeakSet()
    retained_counts = []

    async def sessions():
        async for session in _sessions(count):
            yield session
            await completed.wait()
            completed.clear()
            await asyncio.sleep(0)
            retained_counts.append(len(tasks))

    async def run(session, admission):
        tasks.add(asyncio.current_task())
        completed.set()

    async with trial.open(plan, strategy) as execution:
        execution.sessions = sessions()
        execution.runner.run = run
        await asyncio.wait_for(run_workload(execution, strategy, plan, _ctx(), expected_turns=1), 1)
    assert trial.scheduling[0].completed_sessions == count
    assert max(retained_counts) <= 1


@pytest.mark.parametrize("source_ends", [False, True])
async def test_unbounded_workload_propagates_session_failure_and_joins_active_cleanup(source_ends):
    trial = _Trials(2)
    scheduler = _plugin("turn-open-loop", {"request_rate": 1e9, "max_pending_requests": 2})
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    sibling_running = asyncio.Event()
    source_finished_offering = asyncio.Event()
    released = []
    primary = ValueError("session failed")

    async def sessions():
        async for session in _sessions(2):
            yield session
        source_finished_offering.set()
        if not source_ends:
            await asyncio.Event().wait()

    async def run(session, admission):
        try:
            if session.id == "s0":
                await sibling_running.wait()
                await source_finished_offering.wait()
                raise primary
            sibling_running.set()
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            released.append(session.id)

    async with trial.open(plan, strategy) as execution:
        execution.sessions = sessions()
        execution.runner.run = run
        with pytest.raises(ValueError, match="session failed") as failed:
            await asyncio.wait_for(run_workload(execution, strategy, plan, _ctx(), expected_turns=1), 1)
    assert failed.value is primary
    assert sorted(released) == ["s0", "s1"]
    fact, = trial.scheduling
    assert (fact.offered_sessions, fact.admitted_sessions, fact.completed_sessions) == (2, 2, 0)


async def test_unbounded_workload_joins_session_cleanup_when_caller_cancels_drain():
    trial = _Trials(1)
    scheduler = _plugin("turn-open-loop", {"request_rate": 1e9, "max_pending_requests": 1})
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    started, draining = asyncio.Event(), asyncio.Event()
    released = []
    dequeued = 0

    def record_queue(kind, value):
        if kind != "session_pending":
            return
        nonlocal dequeued
        dequeued += 1
        if dequeued == 2:  # Session followed by the stop marker.
            draining.set()

    async def run(session, admission):
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            released.append(session.id)

    async with trial.open(plan, strategy) as execution:
        execution.runner.run = run
        execution.runner.record_queue = record_queue
        workload = asyncio.create_task(run_workload(execution, strategy, plan, _ctx(), expected_turns=1))
        await asyncio.wait_for(started.wait(), 1)
        await asyncio.wait_for(draining.wait(), 1)
        workload.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(workload, 1)
    assert released == ["s0"]
    assert trial.scheduling[0].termination_reason == "task_cancelled"


@pytest.mark.parametrize("stop_early", [False, True])
async def test_workload_owns_one_guard_per_event_and_releases_both(stop_early):
    token, trial = CancellationToken(), _Trials(3, delay=0)
    token._event = cancellation = _TrackedEvent()
    scheduler = _plugin("turn-open-loop", {
        "request_rate": .001 if stop_early else 1000,
        "max_concurrency": 1, "max_pending_requests": 1,
    })
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    strategy.attempts.failed = failure = _TrackedEvent()
    async with trial.open(plan, strategy) as execution:
        task = asyncio.create_task(run_workload(execution, strategy, plan, SchedulerContext(token), expected_turns=1))
        if stop_early:
            while not trial.session_admissions:
                await asyncio.sleep(0)
            token.cancel("user_stop")
        await asyncio.wait_for(task, 1)
    assert (cancellation.calls, failure.calls) == (1, 1)
    assert cancellation.active == failure.active == 0
    assert trial.scheduling[0].termination_reason == ("user_stop" if stop_early else "source_exhausted")
    assert trial.scheduling[0].completed_sessions == (1 if stop_early else 3)


@pytest.mark.parametrize("cancel_too", [False, True])
async def test_workload_attempt_overflow_interrupts_arrival_but_drains_accepted_ticket(cancel_too):
    from perf_benchmark.pipeline.contracts.scheduler import SchedulingStopped

    trial, waiting, completed = _Trials(2, delay=0), asyncio.Event(), []
    scheduler = _plugin("turn-open-loop", {
        "request_rate": .001, "max_concurrency": 1, "max_pending_requests": 1,
    })
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    ctx = _ctx()
    arrive = strategy.session_clock.arrive
    arrivals = 0

    async def entered_arrival(deadline):
        nonlocal arrivals
        arrivals += 1
        if arrivals == 2:
            waiting.set()
        return await arrive(deadline)

    strategy.session_clock.arrive = entered_arrival

    async def run(session, admission):
        await waiting.wait()
        ticket = await strategy.attempts.offer(admission)
        with pytest.raises(SchedulingStopped, match="attempt_pending_overflow"):
            await strategy.attempts.offer(admission)
        if cancel_too:
            ctx.cancellation.cancel("writer_failure")
        lease = await strategy.attempts.admit(ticket)
        lease.release()
        completed.append(session.id)

    async with trial.open(plan, strategy) as execution:
        execution.runner.run = run
        with pytest.raises(SchedulerOverloaded, match="Attempt pending queue"):
            await asyncio.wait_for(run_workload(execution, strategy, plan, ctx, expected_turns=1), 1)
    fact, = trial.scheduling
    assert completed == ["s0"]
    assert fact.termination_reason == ("writer_failure" if cancel_too else "attempt_pending_overflow")
    assert (fact.offered_sessions, fact.admitted_sessions, fact.completed_sessions) == (1, 1, 1)
    assert (fact.offered_attempts, fact.admitted_attempts, fact.completed_attempts) == (1, 1, 1)


async def test_workload_cancel_guard_does_not_interrupt_full_queue_stop_delivery():
    token, trial = CancellationToken(), _Trials(1, delay=0)
    blocked, release, cancelled = asyncio.Event(), asyncio.Event(), []
    scheduler = _plugin("turn-closed-loop", {"max_concurrency": 1})
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)

    async def worker_started(index):
        blocked.set()
        await release.wait()

    async def cancel(session, reason):
        cancelled.append((session.id, reason))

    async with trial.open(plan, strategy) as execution:
        execution.runner.worker_started = worker_started
        execution.runner.cancel = cancel
        task = asyncio.create_task(run_workload(execution, strategy, plan, SchedulerContext(token), expected_turns=1))
        await asyncio.wait_for(blocked.wait(), 1)
        # The one pending Session fills the queue, so producer finally must wait
        # to deliver its stop marker. Cancelling that wait would strand the worker.
        token.cancel("user_stop")
        await asyncio.sleep(0)
        release.set()
        await asyncio.wait_for(task, 1)
    assert cancelled == [("s0", "user_stop")]
    assert trial.scheduling[0].offered_sessions == 1
    assert trial.scheduling[0].completed_sessions == 0


@pytest.mark.parametrize("token_cancelled", [False, True])
async def test_workload_external_cancel_does_not_send_stop_to_cancelled_workers(token_cancelled):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    third, closed = asyncio.Event(), asyncio.Event()
    token = CancellationToken()
    token._event = cancellation = _TrackedEvent()
    scheduler = _plugin("turn-closed-loop", {"max_concurrency": 1})
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    strategy.attempts.failed = failure = _TrackedEvent()
    producer = None
    offer = strategy.offer_session

    async def offering(session):
        nonlocal producer
        producer = asyncio.current_task()
        return await offer(session)

    strategy.offer_session = offering

    async def sessions():
        async for session in _sessions(3):
            if session.id == "s2":
                third.set()
            yield session

    async def run(session, admission):
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    facts = []
    runner = SimpleNamespace(run=run, cancel=AsyncMock(), worker_started=AsyncMock(),
                             worker_stopped=AsyncMock(), record_queue=lambda *args: None,
                             record_scheduling=facts.append)
    execution = TrialExecution(sessions(), runner)
    task = asyncio.create_task(run_workload(execution, strategy, plan, SchedulerContext(token), expected_turns=1))
    await asyncio.wait_for(third.wait(), 1)
    if token_cancelled:
        token.cancel("user_stop")
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=.3)
    if not done:
        producer.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert done, "external cancellation must abort stop delivery"
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()
    assert cancellation.active == failure.active == 0
    assert facts[0].offered_sessions == 2
    assert facts[0].admitted_sessions == 1


async def test_workload_joins_guard_cleanup_under_repeated_external_cancel():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    cleaning, release, cleaned = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class SlowGuard(asyncio.Event):
        async def wait(self):
            try:
                await super().wait()
            finally:
                cleaning.set()
                await release.wait()
                cleaned.set()

    token = CancellationToken()
    token._event = SlowGuard()
    scheduler = _plugin("turn-closed-loop", {"max_concurrency": 1})
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    runner = SimpleNamespace(run=AsyncMock(), cancel=AsyncMock(), worker_started=AsyncMock(),
                             worker_stopped=AsyncMock(), record_queue=lambda *args: None,
                             record_scheduling=lambda fact: None)
    execution = TrialExecution(_sessions(1), runner)
    task = asyncio.create_task(run_workload(execution, strategy, plan, SchedulerContext(token), expected_turns=1))
    await asyncio.wait_for(cleaning.wait(), 1)
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert cleaned.is_set()


async def test_workload_guard_stop_keeps_producer_cancellable_during_worker_failure():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    third, fail_worker = asyncio.Event(), asyncio.Event()
    token = CancellationToken()
    scheduler = _plugin("turn-closed-loop", {"max_concurrency": 1})
    plan = next(iter(scheduler.trial_plans()))
    strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=0)
    primary = ValueError("writer rejected active Session")
    producer = None
    offer = strategy.offer_session

    async def offering(session):
        nonlocal producer
        producer = asyncio.current_task()
        if session.id == "s2":
            third.set()
        return await offer(session)

    strategy.offer_session = offering

    async def run(session, admission):
        await fail_worker.wait()
        raise primary

    facts = []
    runner = SimpleNamespace(run=run, cancel=AsyncMock(), worker_started=AsyncMock(),
                             worker_stopped=AsyncMock(), record_queue=lambda *args: None,
                             record_scheduling=facts.append)
    execution = TrialExecution(_sessions(3), runner)
    task = asyncio.create_task(run_workload(execution, strategy, plan, SchedulerContext(token), expected_turns=1))
    await asyncio.wait_for(third.wait(), 1)
    token.cancel("writer_failure")
    # Deliver the guard callback and let producer enter stop delivery while
    # the pending Session still fills its queue and the worker remains active.
    for _ in range(4):
        await asyncio.sleep(0)
    fail_worker.set()
    done, _ = await asyncio.wait({task}, timeout=.3)
    if not done:
        producer.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert done, "consumed guard cancellation prevented producer drain"
    with pytest.raises(ValueError) as retained:
        await task
    assert retained.value is primary
    assert facts[0].termination_reason == "writer_failure"
    assert (facts[0].offered_sessions, facts[0].admitted_sessions) == (2, 1)
