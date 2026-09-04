from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
import math
import random
from time import perf_counter_ns

from perf_benchmark.core.lifecycle import SCHEDULER_WORKER_STARTED, SCHEDULER_WORKER_STOPPED
from perf_benchmark.pipeline.contracts.stages import TrialSpec
from perf_benchmark.pipeline.resources import finish_task
from perf_benchmark.runtime.attempt import AttemptPlan, NextTurn


class SchedulingStopped(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class SchedulerOverloaded(RuntimeError):
    pass


def _positive_int(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _positive_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


def validate_common(settings):
    if not isinstance(settings, dict):
        raise ValueError("scheduler settings must be an object")
    if "stop" not in settings:
        if "on_exhausted" in settings:
            raise ValueError("on_exhausted requires an explicit stop")
    else:
        stop = settings["stop"]
        if not isinstance(stop, dict) or set(stop) not in ({"session_count"}, {"duration_s"}):
            raise ValueError("stop must contain exactly one of session_count or duration_s")
        if "session_count" in stop:
            _positive_int(stop["session_count"], "stop.session_count")
        else:
            _positive_number(stop["duration_s"], "stop.duration_s")
        if settings.get("on_exhausted") not in {"cycle", "error"}:
            raise ValueError("on_exhausted must be cycle or error")
    retry = settings.get("retry", {})
    if not isinstance(retry, dict):
        raise ValueError("retry must be an object")
    _positive_int(retry.get("max_attempts", 1), "retry.max_attempts")
    delay = retry.get("delay_s", 0.2)
    if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not math.isfinite(delay) or delay < 0:
        raise ValueError("retry.delay_s must be finite and nonnegative")
    AttemptPlan(**settings.get("control", {}))
    for name in ("continue_on_cancel", "retain_partial"):
        if name in settings and not isinstance(settings[name], bool):
            raise ValueError(f"{name} must be a boolean")
    return settings


def validate_open(settings):
    validate_common(settings)
    if settings.get("arrival_distribution", "constant") not in {"constant", "poisson"}:
        raise ValueError("arrival_distribution must be constant or poisson")
    seed = settings.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    return settings


class RateClock:
    def __init__(self, rate: float, distribution: str, seed: int):
        self.rate, self.distribution = rate, distribution
        self.random = random.Random(seed)
        self.next_ns = None
        self.lock = asyncio.Lock()
        self.rebased = 0

    def interval_ns(self):
        seconds = (
            1.0 / self.rate
            if self.distribution == "constant"
            else self.random.expovariate(self.rate)
        )
        return max(1, int(seconds * 1e9))

    async def arrive(self, deadline_ns: int | None):
        async with self.lock:
            now = perf_counter_ns()
            if deadline_ns is not None and now >= deadline_ns:
                raise SchedulingStopped("duration_elapsed")
            if self.next_ns is None or self.next_ns < now:
                if self.next_ns is not None:
                    self.rebased += 1
                target = now
            else:
                target = self.next_ns
            if deadline_ns is not None and target >= deadline_ns:
                raise SchedulingStopped("duration_elapsed")
            if target > now:
                await asyncio.sleep((target - now) / 1e9)
            self.next_ns = target + self.interval_ns()
            return target, perf_counter_ns()


@dataclass(slots=True, eq=False)
class AttemptTicket:
    target_ns: int
    offered_ns: int
    queued: bool = True


@dataclass(slots=True)
class AttemptLease:
    target_ns: int
    offered_ns: int
    admitted_ns: int
    semaphore: asyncio.Semaphore | None
    released: bool = False

    def release(self):
        if not self.released:
            self.released = True
            if self.semaphore is not None:
                self.semaphore.release()


class AttemptGate:
    def __init__(self, capacity, concurrency, clock, deadline_ns):
        self.capacity, self.clock, self.deadline_ns = capacity, clock, deadline_ns
        self.semaphore = asyncio.Semaphore(concurrency) if concurrency is not None else None
        self.queue = deque()
        self.changed = asyncio.Condition()
        self.failure = None
        self.failed = asyncio.Event()

    async def offer(self, preset=None):
        if self.failure is not None:
            raise SchedulingStopped("attempt_pending_overflow")
        target, offered = preset or (
            await self.clock.arrive(self.deadline_ns)
            if self.clock is not None
            else (perf_counter_ns(), perf_counter_ns())
        )
        if self.deadline_ns is not None and offered >= self.deadline_ns:
            raise SchedulingStopped("duration_elapsed")
        async with self.changed:
            if len(self.queue) >= self.capacity:
                self.failure = SchedulerOverloaded(
                    f"Attempt pending queue exceeded max_pending_requests={self.capacity}"
                )
                self.failed.set()
                self.changed.notify_all()
                raise SchedulingStopped("attempt_pending_overflow")
            ticket = AttemptTicket(target, offered)
            self.queue.append(ticket)
            self.changed.notify_all()
            return ticket

    async def admit(self, ticket):
        async with self.changed:
            await self.changed.wait_for(lambda: not ticket.queued or self.queue[0] is ticket)
            if ticket.queued:
                self.queue.popleft()
                ticket.queued = False
                self.changed.notify_all()
        if self.semaphore is not None:
            await self.semaphore.acquire()
        return AttemptLease(ticket.target_ns, ticket.offered_ns, perf_counter_ns(), self.semaphore)

    async def cancel(self, ticket):
        async with self.changed:
            if ticket.queued:
                self.queue.remove(ticket)
                ticket.queued = False
                self.changed.notify_all()


class TrialPolicy:
    stop_exception = SchedulingStopped

    def __init__(self, settings, parameters, deadline_ns, session_clock=None, request_clock=None):
        self.settings, self.parameters, self.deadline_ns = settings, parameters, deadline_ns
        self.session_clock = session_clock
        self.request_clock = request_clock
        self.single_open = parameters["scheduler_mode"] == "single-turn-open-loop"
        self.first_arrivals = {}
        self.attempts = AttemptGate(
            parameters["max_pending_requests"], parameters.get("max_concurrency"),
            request_clock, deadline_ns,
        )

    async def offer_session(self, session):
        if self.attempts.failed.is_set():
            raise SchedulingStopped("attempt_pending_overflow")
        if self.session_clock is None:
            now = perf_counter_ns()
            return now, now
        arrival_task = asyncio.create_task(self.session_clock.arrive(self.deadline_ns))
        failure_task = asyncio.create_task(self.attempts.failed.wait())
        try:
            done, _ = await asyncio.wait(
                (arrival_task, failure_task), return_when=asyncio.FIRST_COMPLETED
            )
            if failure_task in done:
                raise SchedulingStopped("attempt_pending_overflow")
            arrival = arrival_task.result()
        finally:
            for task in (arrival_task, failure_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(arrival_task, failure_task, return_exceptions=True)
        if self.deadline_ns is not None and arrival[1] >= self.deadline_ns:
            raise SchedulingStopped("duration_elapsed")
        if self.single_open:
            self.first_arrivals[session.id] = arrival
        return arrival

    async def admit_session(self, session, ctx):
        return None

    def begin_turn(self, turn, ctx):
        if self.deadline_ns is not None and perf_counter_ns() >= self.deadline_ns:
            return "duration_elapsed"
        return None

    async def offer_attempt(self, session, turn, attempt, ctx):
        preset = self.first_arrivals.pop(session.id, None) if attempt == 1 and turn.ordinal == 0 else None
        return await self.attempts.offer(preset)

    async def admit_attempt(self, ticket, turn, attempt, ctx):
        return await self.attempts.admit(ticket)

    async def cancel_attempt(self, ticket):
        await self.attempts.cancel(ticket)

    def plan_attempt(self, turn, attempt, ctx):
        return AttemptPlan(**self.settings.get("control", {}))

    def retry_delay(self, result):
        retry = self.settings.get("retry", {})
        return (
            retry.get("delay_s", 0.2)
            if result.status == "failed" and result.retryable and result.recoverable
            and result.attempt < retry.get("max_attempts", 1)
            else None
        )

    async def run_turn(self, turn, control, ctx):
        result = await control.send()
        while result is not None and (delay := self.retry_delay(result)) is not None:
            if self.deadline_ns is not None:
                remaining = max(0.0, (self.deadline_ns - perf_counter_ns()) / 1e9)
                if delay >= remaining:
                    if remaining:
                        await asyncio.sleep(remaining)
                    control.stop_reason = "duration_elapsed"
                    return result
            retried = await control.retry(delay)
            if retried is None:
                return result
            result = retried
        return result

    def next_turn(self, turn, result, ctx):
        if self.deadline_ns is not None and perf_counter_ns() >= self.deadline_ns:
            return NextTurn(False, cancel_reason="duration_elapsed")
        proceed = result.status == "succeeded" or (
            result.status == "cancelled" and self.settings.get("continue_on_cancel", False)
        )
        return NextTurn(proceed, bool(self.settings.get("retain_partial", False)))

    def diagnostics(self):
        clocks = [clock for clock in (self.session_clock, self.request_clock) if clock is not None]
        return {
            "demand_limited": any(clock.rebased for clock in clocks),
            "rate_clock_rebases": sum(clock.rebased for clock in clocks),
        }


def _clock(rate, settings, seed):
    return RateClock(float(rate), settings.get("arrival_distribution", "constant"), seed)


def make_policy(settings, parameters, started_ns):
    stop = parameters.get("stop")
    deadline = (
        started_ns + int(stop["duration_s"] * 1e9)
        if stop is not None and "duration_s" in stop
        else None
    )
    mode, seed = parameters["scheduler_mode"], settings.get("seed", 0)
    if mode == "single-turn-open-loop":
        session_clock = _clock(parameters["request_rate"], settings, seed + 1)
        request_clock = session_clock
    elif mode == "multi-turn-open-loop":
        session_clock = _clock(parameters["session_rate"], settings, seed + 1)
        request_clock = _clock(parameters["request_rate"], settings, seed + 2)
    else:
        session_clock = request_clock = None
    return TrialPolicy(settings, parameters, deadline, session_clock, request_clock)


async def _observe_queue(runner, kind, value):
    observer = getattr(runner, "scheduler_queue", None)
    if observer is not None:
        observer(kind, value)


async def run_workload(execution, policy, ctx):
    parameters = execution.trial.parameters
    active_limit = parameters.get("max_active_sessions")
    pending_limit = parameters["max_pending_sessions"]
    open_loop = parameters["scheduler_mode"].endswith("open-loop")
    queue = asyncio.Queue(maxsize=pending_limit)
    stop = object()
    producer_failure = None
    producer_done_ns = None
    produced = 0
    aborting = False

    async def produce():
        nonlocal producer_failure, produced, producer_done_ns
        try:
            async for session in execution.sessions:
                if ctx.cancellation.is_cancelled() or (
                    policy.deadline_ns is not None and perf_counter_ns() >= policy.deadline_ns
                ):
                    break
                expected_turns = 1 if parameters["scheduler_mode"].startswith("single-turn") else 2
                if (len(session.turns) == 1) != (expected_turns == 1):
                    raise ValueError(
                        f"{parameters['scheduler_mode']} received a Session with {len(session.turns)} Turns"
                    )
                target, offered = await policy.offer_session(session)
                session.measurements.target_ns, session.measurements.offered_ns = target, offered
                try:
                    queue.put_nowait(session)
                except asyncio.QueueFull:
                    if not open_loop:
                        await queue.put(session)
                    else:
                        producer_failure = SchedulerOverloaded(
                            f"Session pending queue exceeded max_pending_sessions={pending_limit}"
                        )
                        break
                produced += 1
                await _observe_queue(execution.runner, "session_pending", queue.qsize())
        except SchedulingStopped:
            pass
        except BaseException as exc:
            producer_failure = exc
        finally:
            producer_done_ns = perf_counter_ns()
            if not aborting:
                count = active_limit or 1
                for _ in range(count):
                    await queue.put(stop)

    async def worker(index):
        fields = {
            "stage": "scheduler", "trial_id": execution.trial.id,
            "data": {"worker": index},
        }
        await ctx.events.emit(SCHEDULER_WORKER_STARTED, **fields)
        try:
            while True:
                item = await queue.get()
                try:
                    await _observe_queue(execution.runner, "session_pending", queue.qsize())
                    if item is stop:
                        return
                    if ctx.cancellation.is_cancelled():
                        await execution.runner.cancel(item, ctx.cancellation.reason)
                    else:
                        await execution.runner.run(item)
                finally:
                    queue.task_done()
        finally:
            await ctx.events.emit(SCHEDULER_WORKER_STOPPED, **fields)

    producer = asyncio.create_task(produce())
    tasks = [producer]
    workers = []
    try:
        if active_limit is None:
            async def dispatch():
                while True:
                    item = await queue.get()
                    queue.task_done()
                    await _observe_queue(execution.runner, "session_pending", queue.qsize())
                    if item is stop:
                        break
                    task = asyncio.create_task(execution.runner.run(item))
                    workers.append(task)
                if workers:
                    await asyncio.gather(*workers)
            tasks.append(asyncio.create_task(dispatch()))
        else:
            tasks.extend(asyncio.create_task(worker(index)) for index in range(active_limit))
        await asyncio.gather(*tasks)
    except BaseException as error:
        aborting = True
        async def drain():
            for task in [*tasks, *workers]:
                if not task.done() and not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, *workers, return_exceptions=True)
        await finish_task(asyncio.create_task(drain()))
        raise error
    diagnostics = policy.diagnostics()
    drain_ms = (perf_counter_ns() - producer_done_ns) / 1e6 if producer_done_ns else 0.0
    diagnostics["partial_sessions"] = execution.trial.cancelled_sessions
    diagnostics["drain_duration_ms"] = drain_ms
    execution.trial.parameters.update(
        demand_limited=diagnostics["demand_limited"], drain_duration_ms=drain_ms
    )
    observer = getattr(execution.runner, "scheduler_diagnostics", None)
    if observer is not None:
        observer(diagnostics)
    failure = producer_failure or policy.attempts.failure
    if failure is not None:
        raise failure


def trial_parameters(settings, mode, **values):
    maximum = values.get("max_concurrency")
    pending_requests = values.get("max_pending_requests") or values.get("max_active_sessions")
    parameters = {
        "scheduler_mode": mode,
        "stop": dict(settings["stop"]) if "stop" in settings else None,
        **values,
        "max_pending_requests": pending_requests,
        "max_pending_sessions": values.get("max_pending_sessions") or pending_requests,
        "ready_capacity": maximum or pending_requests,
    }
    if "stop" in settings:
        parameters["on_exhausted"] = settings["on_exhausted"]
    return parameters


class SchedulerBase:
    def trial_specs(self, ctx):
        raise NotImplementedError

    async def schedule(self, trials, ctx):
        for spec in self.trial_specs(ctx):
            if ctx.cancellation.is_cancelled():
                return
            started_ns = perf_counter_ns()
            policy = make_policy(ctx.settings, spec.parameters, started_ns)
            async with trials.open(spec, policy=policy) as execution:
                await run_workload(execution, policy, ctx)


def sweep_specs(settings, mode, values):
    repetitions = _positive_int(settings.get("repetitions", 1), "repetitions")
    for maximum in values:
        point = f"max-concurrency-{maximum}"
        for repetition in range(1, repetitions + 1):
            yield TrialSpec(
                point if repetitions == 1 else f"{point}-repetition-{repetition}",
                {
                    **trial_parameters(
                        settings, mode, max_concurrency=maximum,
                        max_active_sessions=maximum,
                    ),
                    "repetition": repetition,
                    "expected_repetitions": repetitions,
                    "sweep_point_id": point,
                },
            )


__all__ = [
    "SchedulerBase", "SchedulerOverloaded", "SchedulingStopped", "RateClock",
    "run_workload", "sweep_specs", "trial_parameters", "validate_common", "validate_open",
    "_positive_int", "_positive_number",
]
