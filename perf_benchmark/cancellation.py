from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import Literal, Protocol

from perf_benchmark.core.diagnostics import persisted_error, redacted_error
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.core.runtime_adapter import RuntimeAdapter
from perf_benchmark.distributions import (
    DistributionConfig,
    DurationDistributionConfig,
    IntegerDistributionConfig,
    compile_distribution,
)
from perf_benchmark.randomness import keyed_rng


class CancellationPolicy(Protocol):
    chunk: IntegerDistributionConfig | None
    time: DurationDistributionConfig | None


class CancellationClock(Protocol):
    def monotonic_ns(self) -> int: ...

    async def sleep_until(self, target_ns: int) -> None: ...


class CancellationPublisher(Protocol):
    origin_ns: int

    def monotonic_ns(self) -> int: ...


@dataclass(frozen=True, slots=True)
class CancellationPlan:
    policy: CancellationPolicy
    global_seed: int
    trial_identity: str

    def independent_attempt(
        self, sequence_id: str, attempt_ordinal: int = 0
    ) -> AttemptCancellationContext:
        return AttemptCancellationContext(self, sequence_id, None, attempt_ordinal)

    def session_turn_attempt(
        self, sequence_id: str, turn_id: str, attempt_ordinal: int
    ) -> AttemptCancellationContext:
        return AttemptCancellationContext(self, sequence_id, turn_id, attempt_ordinal)


@dataclass(frozen=True, slots=True)
class AttemptCancellationContext:
    plan: CancellationPlan
    sequence_id: str
    turn_id: str | None
    attempt_ordinal: int


@dataclass(frozen=True, slots=True)
class CancellationTrigger:
    dimension: Literal["chunk", "time"]
    elapsed_ns: int


def _sample_threshold(
    config: DistributionConfig | None,
    context: AttemptCancellationContext,
    dimension: Literal["chunk", "time"],
    integer: bool,
) -> int | None:
    if config is None:
        return None
    plan = context.plan
    rng = keyed_rng(
        plan.global_seed,
        "response-cancellation",
        plan.trial_identity,
        "independent" if context.turn_id is None else "session-turn",
        context.sequence_id,
        context.turn_id or "",
        context.attempt_ordinal,
        dimension,
    )
    return int(compile_distribution(config, integer=integer).sample(rng))


class AttemptCancellation:
    """Attempt-scoped threshold sampling and cancellation signalling."""

    def __init__(self, context: AttemptCancellationContext):
        policy = context.plan.policy
        self.chunk_threshold = _sample_threshold(policy.chunk, context, "chunk", True)
        self.time_threshold_ns = _sample_threshold(policy.time, context, "time", False)
        self.started_ns: int | None = None
        self.started_offset_ns: int | None = None
        self.output_chunks = 0
        self.trigger: CancellationTrigger | None = None
        self.signal = asyncio.get_running_loop().create_future()

    def start(self, started_ns: int, started_offset_ns: int) -> None:
        self.started_ns = started_ns
        self.started_offset_ns = started_offset_ns

    def observe_output_chunk(self, offset_ns: int) -> bool:
        self.output_chunks += 1
        if self.output_chunks == self.chunk_threshold:
            if self.started_offset_ns is None:
                raise RuntimeError("Attempt cancellation has not started")
            self._select("chunk", max(0, offset_ns - self.started_offset_ns))
            return True
        return False

    def select_time(self) -> None:
        if self.time_threshold_ns is not None:
            self._select("time", self.time_threshold_ns)

    def _select(self, dimension: Literal["chunk", "time"], elapsed_ns: int) -> None:
        candidate = CancellationTrigger(dimension, elapsed_ns)
        if (
            self.trigger is None
            or candidate.elapsed_ns < self.trigger.elapsed_ns
            or (candidate.elapsed_ns == self.trigger.elapsed_ns and candidate.dimension == "chunk")
        ):
            self.trigger = candidate
        if not self.signal.done():
            self.signal.set_result(None)


async def _time_trigger(state: AttemptCancellation, clock: CancellationClock) -> None:
    assert state.started_ns is not None and state.time_threshold_ns is not None
    await clock.sleep_until(state.started_ns + state.time_threshold_ns)
    state.select_time()


def _cancelled_result(
    spec, started, completed, state, diagnostic=None, result=None, propagation_mode=None
):
    trigger = state.trigger
    message = (
        "response cancellation threshold reached"
        if trigger is None
        else f"{trigger.dimension} threshold reached"
    )
    if diagnostic is not None:
        message = f"{message}; {diagnostic}"
    if result is not None:
        return replace(
            result,
            outcome=RequestOutcome.CANCELLED,
            error_code="response-stream-policy",
            error_message=message,
            cancellation_trigger=None if trigger is None else trigger.dimension,
            cancellation_chunk_threshold=state.chunk_threshold,
            cancellation_time_threshold_ns=state.time_threshold_ns,
            cancellation_observed_chunks=state.output_chunks,
            cancellation_elapsed_ns=None if trigger is None else trigger.elapsed_ns,
            cancellation_propagation_mode=propagation_mode,
        )
    return RequestResult(
        spec,
        RequestOutcome.CANCELLED,
        spec.scheduled_offset_ns,
        started,
        None,
        completed,
        error_code="response-stream-policy",
        error_message=message,
        cancellation_trigger=None if trigger is None else trigger.dimension,
        cancellation_chunk_threshold=state.chunk_threshold,
        cancellation_time_threshold_ns=state.time_threshold_ns,
        cancellation_observed_chunks=state.output_chunks,
        cancellation_elapsed_ns=None if trigger is None else trigger.elapsed_ns,
        cancellation_propagation_mode=propagation_mode,
    )


def _completion_wins(result: RequestResult, state: AttemptCancellation) -> bool:
    trigger = state.trigger
    completed_elapsed_ns = max(0, result.completed_offset_ns - (state.started_offset_ns or 0))
    return result.outcome is not RequestOutcome.CANCELLED and (
        trigger is None or completed_elapsed_ns <= trigger.elapsed_ns
    )


async def run_cancellable_attempt(
    client: RuntimeAdapter,
    spec: RequestSpec,
    observer: object,
    state: AttemptCancellation | None,
    clock: CancellationClock,
    publisher: CancellationPublisher,
    started: int,
) -> RequestResult:
    if state is None:
        return await client.execute(spec, observer)
    handoff = asyncio.get_running_loop().create_future()

    def mark_handoff() -> None:
        if state.started_ns is None:
            state.start(clock.monotonic_ns(), publisher.monotonic_ns() - publisher.origin_ns)
        if not handoff.done():
            handoff.set_result(None)

    if not getattr(client, "supports_transport_handoff", False):
        mark_handoff()
    else:
        try:
            setattr(observer, "on_transport_handoff", mark_handoff)
        except AttributeError:
            raise TypeError("Transport-aware RuntimeAdapter requires a mutable observer")
    execution = asyncio.create_task(client.execute(spec, observer))
    timer = None
    try:
        while True:
            if handoff.done() and timer is None and state.time_threshold_ns is not None:
                timer = asyncio.create_task(_time_trigger(state, clock))
            handoff_waiter = None if handoff.done() else handoff
            waiters = tuple(item for item in (state.signal, timer, handoff_waiter) if item is not None)
            done, _ = await asyncio.wait((execution, *waiters), return_when=asyncio.FIRST_COMPLETED)
            if handoff in done and timer is None and state.time_threshold_ns is not None:
                timer = asyncio.create_task(_time_trigger(state, clock))
                if execution not in done and state.signal not in done:
                    continue
            break
        if (
            state.time_threshold_ns is not None
            and state.started_ns is not None
            and clock.monotonic_ns() >= state.started_ns + state.time_threshold_ns
        ):
            state.select_time()
        if execution.done():
            result = execution.result()
            if _completion_wins(result, state):
                return result
        diagnostic = None
        propagation_mode = None
        try:
            propagation = await client.cancel(spec.attempt_id)
            propagation_mode = None if propagation.mode is None else propagation.mode.value
            if not propagation.accepted:
                diagnostic = "cancellation propagation rejected"
            elif propagation.diagnostic is not None:
                diagnostic = persisted_error(RuntimeError(propagation.diagnostic))
        except Exception as error:
            diagnostic = f"cancellation propagation failed: {redacted_error(error)}"
        completed_result = None
        if execution.done() and not execution.cancelled():
            completed_result = execution.result()
            if _completion_wins(completed_result, state):
                return completed_result
        if not execution.done():
            execution.cancel()
        await asyncio.gather(execution, return_exceptions=True)
        if execution.done() and not execution.cancelled():
            completed_result = execution.result()
            if _completion_wins(completed_result, state):
                return completed_result
        return _cancelled_result(
            spec,
            started,
            publisher.monotonic_ns() - publisher.origin_ns,
            state,
            diagnostic,
            completed_result,
            propagation_mode,
        )
    except BaseException:
        if not execution.done():
            execution.cancel()
        await asyncio.gather(execution, return_exceptions=True)
        raise
    finally:
        if timer is not None:
            timer.cancel()
            await asyncio.gather(timer, return_exceptions=True)
