import asyncio
from contextlib import asynccontextmanager
from time import perf_counter_ns

import pytest

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.contracts.stages import TrialExecution
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.scheduler.multi_turn_closed_loop import MultiTurnClosedLoopScheduler
from perf_benchmark.plugins.scheduler.single_turn_closed_loop import SingleTurnClosedLoopScheduler
from perf_benchmark.plugins.scheduler.single_turn_closed_loop._shared import (
    RateClock, SchedulerOverloaded, make_policy,
)
from perf_benchmark.runtime.attempt import AttemptResult


async def _sessions(count, turns=1):
    for index in range(count):
        session = Session(
            id=f"s{index}",
            turns=[
                Turn(id=f"s{index}-t{turn}", ordinal=turn, request_payload_ref=PayloadRef(0, 1))
                for turn in range(turns)
            ],
        )
        session.link()
        yield session


class _Trials:
    def __init__(self, count, turns=1, delay=0.001):
        self.count, self.turns, self.delay = count, turns, delay
        self.specs, self.active, self.maximum = [], 0, 0

    @asynccontextmanager
    async def open(self, spec, policy=None):
        self.specs.append(spec)
        owner = self

        class Runner:
            async def run(self, session):
                owner.active += 1
                owner.maximum = max(owner.maximum, owner.active)
                await asyncio.sleep(owner.delay)
                owner.active -= 1

            async def cancel(self, session, reason):
                pass

        yield TrialExecution(
            Trial(id=f"trial-{len(self.specs)}", parameters=dict(spec.parameters)),
            _sessions(self.count, self.turns),
            Runner(),
        )


async def test_single_turn_closed_loop_merges_serial_sweep(stage_context):
    settings = {
        "max_concurrency": [1, 3],
        "repetitions": 2,
        "stop": {"session_count": 4},
        "on_exhausted": "error",
    }
    trials = _Trials(4)
    await SingleTurnClosedLoopScheduler().schedule(
        trials, stage_context("scheduler", settings, Run(name="sweep"))
    )
    assert [spec.name for spec in trials.specs] == [
        "max-concurrency-1-repetition-1",
        "max-concurrency-1-repetition-2",
        "max-concurrency-3-repetition-1",
        "max-concurrency-3-repetition-2",
    ]
    assert [spec.parameters["max_concurrency"] for spec in trials.specs] == [1, 1, 3, 3]


async def test_multi_turn_closed_loop_separates_active_sessions_from_attempt_limit(stage_context):
    settings = {
        "max_active_sessions": 100,
        "max_concurrency": 10,
        "stop": {"session_count": 100},
        "on_exhausted": "error",
    }
    trials = _Trials(100, turns=2, delay=0.01)
    await MultiTurnClosedLoopScheduler().schedule(
        trials, stage_context("scheduler", settings, Run(name="multi"))
    )
    assert trials.maximum == 100
    assert trials.specs[0].parameters["max_active_sessions"] == 100
    assert trials.specs[0].parameters["max_concurrency"] == 10


def test_registry_exposes_only_four_explicit_scheduler_plugins():
    assert create_registry().names("scheduler") == (
        "multi-turn-closed-loop",
        "multi-turn-open-loop",
        "single-turn-closed-loop",
        "single-turn-open-loop",
    )


@pytest.mark.parametrize(
    "name,settings",
    [
        ("single-turn-closed-loop", {"max_concurrency": 1}),
        ("single-turn-open-loop", {"request_rate": 1, "max_pending_requests": 1}),
        ("multi-turn-closed-loop", {"max_active_sessions": 2, "max_concurrency": 1}),
        ("multi-turn-open-loop", {
            "session_rate": 1,
            "request_rate": 1,
            "max_pending_sessions": 1,
            "max_pending_requests": 1,
        }),
    ],
)
def test_all_scheduler_plugins_allow_selector_sized_default_stop(name, settings):
    create_registry().create("scheduler", name, settings)


@pytest.mark.parametrize(
    "name,settings,message",
    [
        ("single-turn-closed-loop", {"max_concurrency": 1, "on_exhausted": "cycle"},
         "explicit stop"),
        ("single-turn-open-loop", {"request_rate": 1, "max_pending_requests": 1,
          "stop": {"session_count": 1}, "on_exhausted": "error", "max_concurrency": 0},
         "max_concurrency"),
        ("multi-turn-closed-loop", {"max_active_sessions": 2, "max_concurrency": 3,
          "stop": {"session_count": 1}, "on_exhausted": "error"}, "greater"),
        ("multi-turn-open-loop", {"session_rate": 1, "request_rate": 1,
          "max_pending_sessions": 1, "max_pending_requests": 1,
          "stop": {"session_count": 1, "duration_s": 1}, "on_exhausted": "cycle"},
         "exactly one"),
    ],
)
def test_configuration_is_strict(name, settings, message):
    with pytest.raises(ValueError, match=message):
        create_registry().create("scheduler", name, settings)


async def test_attempt_gate_is_fifo_and_concurrency_is_optional():
    parameters = {
        "scheduler_mode": "multi-turn-closed-loop",
        "stop": {"session_count": 2},
        "max_pending_requests": 2,
        "max_concurrency": 1,
    }
    policy = make_policy(
        {"arrival_distribution": "constant", "seed": 0}, parameters, perf_counter_ns()
    )
    policy.request_clock = policy.attempts.clock = None
    first, second = await policy.attempts.offer(), await policy.attempts.offer()
    lease = await policy.attempts.admit(first)
    waiting = asyncio.create_task(policy.attempts.admit(second))
    await asyncio.sleep(0)
    assert not waiting.done()
    lease.release()
    second_lease = await waiting
    assert first.offered_ns <= second.offered_ns <= second_lease.admitted_ns
    second_lease.release()

    parameters["max_concurrency"] = None
    unbounded = make_policy({}, parameters, perf_counter_ns())
    unbounded.request_clock = unbounded.attempts.clock = None
    ticket = await unbounded.attempts.offer()
    assert (await unbounded.attempts.admit(ticket)).semaphore is None


async def test_pending_overflow_stops_arrivals_but_keeps_accepted_ticket():
    parameters = {
        "scheduler_mode": "multi-turn-closed-loop",
        "stop": {"session_count": 2},
        "max_pending_requests": 1,
        "max_concurrency": 1,
    }
    policy = make_policy({}, parameters, perf_counter_ns())
    accepted = await policy.attempts.offer()
    with pytest.raises(Exception, match="attempt_pending_overflow"):
        await policy.attempts.offer()
    assert isinstance(policy.attempts.failure, SchedulerOverloaded)
    lease = await policy.attempts.admit(accepted)
    lease.release()


async def test_attempt_overflow_wakes_a_waiting_session_rate_clock():
    parameters = {
        "scheduler_mode": "multi-turn-open-loop",
        "stop": {"session_count": 2},
        "session_rate": 0.001,
        "request_rate": 1,
        "max_pending_requests": 1,
        "max_concurrency": 1,
    }
    policy = make_policy(
        {"arrival_distribution": "constant", "seed": 0}, parameters, perf_counter_ns()
    )
    await policy.offer_session(Session(id="first", turns=[]))
    waiting = asyncio.create_task(policy.offer_session(Session(id="second", turns=[])))
    await asyncio.sleep(0)

    await policy.attempts.offer()
    with pytest.raises(Exception, match="attempt_pending_overflow"):
        await policy.attempts.offer()
    with pytest.raises(Exception, match="attempt_pending_overflow"):
        await asyncio.wait_for(waiting, 0.1)


async def test_rate_clock_uses_absolute_targets_and_rebases_without_catchup():
    clock = RateClock(1000, "constant", 0)
    first, _ = await clock.arrive(None)
    second, _ = await clock.arrive(None)
    assert second - first == 1_000_000
    clock.next_ns = perf_counter_ns() - 1
    rebased, offered = await clock.arrive(None)
    assert offered >= rebased
    assert clock.rebased == 1


async def test_poisson_seed_reproduces_intervals():
    left, right = RateClock(100000, "poisson", 7), RateClock(100000, "poisson", 7)
    assert [left.interval_ns() for _ in range(4)] == [right.interval_ns() for _ in range(4)]


async def test_duration_stops_retry_at_deadline_without_discarding_failed_attempt():
    started = perf_counter_ns()
    parameters = {
        "scheduler_mode": "multi-turn-closed-loop",
        "stop": {"duration_s": 0.01},
        "max_pending_requests": 1,
        "max_concurrency": 1,
    }
    policy = make_policy(
        {"retry": {"max_attempts": 2, "delay_s": 60}}, parameters, started
    )
    failed = AttemptResult(
        "turn", 1, status="failed", retryable=True, recoverable=True
    )

    class Control:
        stop_reason = None

        async def send(self):
            return failed

        async def retry(self, delay):
            raise AssertionError("retry must not be offered after the duration deadline")

    control = Control()
    assert await policy.run_turn(None, control, None) is failed
    assert control.stop_reason == "duration_elapsed"
