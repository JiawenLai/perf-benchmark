from __future__ import annotations

from result_facts_support import STEADY_POLICY, run_facts, trial_facts

import asyncio
import sqlite3
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone

import pytest

from perf_benchmark.core.events import (
    AdmissionTerminalOutcome,
    ClientLagSampled,
    FirstOutputReceived,
    PermitCreated,
    PermitUnmet,
    PhaseChanged,
    QueueSampled,
    RequestAdmissionTerminated,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RequestScheduled,
    RequestStarted,
    SchedulerInvariantCode,
    SchedulerInvariantFailed,
    SessionCompleted,
    SessionFailed,
    SessionReady,
    SessionRunning,
    SessionStarted,
    SessionThinking,
    RequestCancelled,
    RunPhase,
    TrialDrainTimedOut,
    TrialDraining,
)
from perf_benchmark.core.models import (
    ArrivalKind,
    ChatInput,
    CompletionInput,
    ExecutionSequence,
    Message,
    ReadyDispatch,
    RequestTemplate,
    SessionErrorAction,
    Turn,
    WorkloadView,
)
from perf_benchmark.plugins.host.catalog import PluginActivation
from perf_benchmark.core.runtime_adapter import (
    CancellationPropagation,
    CancellationPropagationMode,
)
from perf_benchmark.core.runtime import (
    DrainTimeoutError,
    ResponseEventAccumulator,
    ResponseCompleted,
    RequestLifecycleState,
    RequestOutcome,
    RequestResult,
    TextDelta,
)
from perf_benchmark.config.models import RequestRetryConfig, ResponseCancellationConfig
from perf_benchmark.engine.policies.cancellation import CancellationPlan
from perf_benchmark.engine.policies.retry import RequestRetryPlan
from perf_benchmark.engine.policies.admission import AdmitRequestDecision
from perf_benchmark.engine.policies.admission import AlwaysAdmit
from perf_benchmark.engine.policies.admission import DeferRequestDecision
from perf_benchmark.engine.policies.admission import RejectRequestDecision
from perf_benchmark.engine.policies.arrival import RequestRateArrival
from perf_benchmark.engine.support.events import EventPublisher
from perf_benchmark.engine.kernel.load_engine import LoadEngine
from perf_benchmark.engine.kernel.runtime_types import TrialExecutionSummary as TrialSummary
from perf_benchmark.engine.kernel.terminalization import SchedulerInvariantError
from perf_benchmark.engine.policies.session import (
    AppendActualOutputPolicy,
    FixedSessionArrivalRateAdmission,
    FixedThinkTime,
    HistoricalSessionArrivalAdmission,
    RecordedContextPolicy,
    RecordedCompletionGapThinkTime,
    SessionErrorPolicy,
    WeightedReadyVsNewAdmission,
    ZeroThinkTime,
)
from perf_benchmark.engine.kernel.trial import (
    ActivateSession,
    AdmitRequest as TrialAdmitRequest,
    ArrivalMode,
    CapacityArrival,
    CompleteRequest as TrialCompleteRequest,
    DeferRequest as TrialDeferRequest,
    DispatchTurn,
    HistoricalArrival,
    NotApplicablePolicy,
    ReadySelectionPolicy,
    ResolvedSchedulingPolicy,
    RetryRequest as TrialRetryRequest,
    SessionExecutionOptions,
    SnapshotCause,
    TrialInput,
    TrialLimits,
)
from perf_benchmark.core.randomness import SchedulingRandomness
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.facts import SchedulingFacts, SchedulingExecution
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest


class RecordingFeed:
    def __init__(self, count: int) -> None:
        self._units = [
            ExecutionSequence(
                sequence_id=f"unit-{index}",
                workload_view=WorkloadView.REQUEST,
                request_projection_id=f"unit-{index}",
                turns=(
                    Turn(
                        f"unit-{index}",
                        0,
                        RequestTemplate(
                            source_request_id=f"source-{index}",
                            input=ChatInput(messages=(Message("user", str(index)),)),
                            expected_input_tokens=1,
                            max_output_tokens=2,
                        ),
                    ),
                ),
                serialized_bytes=100,
            )
            for index in range(count)
        ]
        self._position = 0
        self.fetches: list[tuple[int, int]] = []
        self.starvation_ns: list[int] = []

    async def fetch_units_async(self, max_units: int, max_bytes: int):
        self.fetches.append((max_units, max_bytes))
        result = self._units[self._position : self._position + max_units]
        self._position += len(result)
        return result

    def exhausted(self) -> bool:
        return self._position >= len(self._units)

    def record_starvation(self, duration_ns: int) -> None:
        self.starvation_ns.append(duration_ns)


def _assert_summary_with_buffer_high_water(summary, expected, units: int) -> None:
    assert replace(summary, max_buffered_units=0, max_buffered_mb=0) == expected
    assert summary.max_buffered_units == units
    assert summary.max_buffered_mb == pytest.approx(units * 100 / (1024 * 1024))


class TrialSessionFeed:
    def __init__(
        self,
        session_count: int,
        turns: int = 2,
        *,
        serialized_bytes: int = 100,
        historical_starts: tuple[datetime | None, ...] | None = None,
    ) -> None:
        self._units = []
        self._turns = {}
        self._turn_count = turns
        self._position = 0
        self.fetches: list[tuple[int, int]] = []
        for session_index in range(session_count):
            unit_id = f"session-unit-{session_index}"
            self._units.append(
                ExecutionSequence(
                    sequence_id=unit_id,
                    workload_view=WorkloadView.SESSION,
                    session_key=unit_id,
                    user_key=f"user-{session_index}",
                    turn_count=turns,
                    historical_started_at=(
                        None if historical_starts is None else historical_starts[session_index]
                    ),
                    serialized_bytes=serialized_bytes,
                    turn_offset=session_index * turns,
                )
            )
            for ordinal in range(turns):
                self._turns[(unit_id, ordinal)] = Turn(
                    turn_id=f"{unit_id}-turn-{ordinal}",
                    ordinal=ordinal,
                    request=RequestTemplate(
                        source_request_id=f"{unit_id}-request-{ordinal}",
                        input=ChatInput(
                            messages=(Message("user", f"question-{session_index}-{ordinal}"),)
                        ),
                        expected_input_tokens=1,
                        max_output_tokens=2,
                    ),
                )

    async def fetch_units_async(self, max_units: int, max_bytes: int):
        self.fetches.append((max_units, max_bytes))
        result = self._units[self._position : self._position + max_units]
        self._position += len(result)
        return result

    async def fetch_turn_async(self, turn_offset: int, ordinal: int) -> Turn:
        unit = self._units[turn_offset // self._turn_count]
        return self._turns[(unit.unit_id, ordinal)]

    def exhausted(self) -> bool:
        return self._position >= len(self._units)


class CyclingSessionFeed(TrialSessionFeed):
    async def fetch_units_async(self, max_units: int, max_bytes: int):
        self.fetches.append((max_units, max_bytes))
        result = []
        for _ in range(max_units):
            result.append(self._units[self._position % len(self._units)])
            self._position += 1
        return result

    def exhausted(self) -> bool:
        return False


class HistoricalFeed(RecordingFeed):
    def __init__(self, timestamps: list[object | None]) -> None:
        super().__init__(len(timestamps))
        self._units = [
            replace(
                unit,
                turns=(
                    replace(
                        unit.turns[0],
                        request=replace(
                            unit.request,
                            historical_created_at=(
                                None
                                if timestamp is None
                                else (
                                    timestamp
                                    if isinstance(timestamp, datetime)
                                    else (
                                        datetime.fromtimestamp(timestamp, tz=timezone.utc)
                                        if isinstance(timestamp, (int, float))
                                        else timestamp
                                    )
                                )
                            ),
                        ),
                    ),
                ),
            )
            for unit, timestamp in zip(self._units, timestamps, strict=True)
        ]


class CyclingFeed(RecordingFeed):
    async def fetch_units_async(self, max_units: int, max_bytes: int):
        self.fetches.append((max_units, max_bytes))
        return [self._units[0] for _ in range(max_units)]

    def exhausted(self) -> bool:
        return False


class OverflowFeed(RecordingFeed):
    async def fetch_units_async(self, max_units: int, max_bytes: int):
        self.fetches.append((max_units, max_bytes))
        self._position = len(self._units)
        return self._units[: max_units + 1]


class ByteBoundFeed(RecordingFeed):
    def __init__(self, count: int, unit_bytes: int) -> None:
        super().__init__(count)
        self._units = [replace(unit, serialized_bytes=unit_bytes) for unit in self._units]

    async def fetch_units_async(self, max_units: int, max_bytes: int):
        self.fetches.append((max_units, max_bytes))
        result = []
        used_bytes = 0
        while self._position < len(self._units) and len(result) < max_units:
            unit = self._units[self._position]
            if used_bytes + unit.serialized_bytes > max_bytes:
                break
            result.append(unit)
            used_bytes += unit.serialized_bytes
            self._position += 1
        return result


class OrderedClock:
    def __init__(self) -> None:
        self.reads = 0

    def monotonic_ns(self) -> int:
        self.reads += 1
        return self.reads

    async def sleep_until(self, _due_ns: int) -> None:
        await asyncio.Future()


class AdvancingClock:
    def __init__(self) -> None:
        self.now = 0

    def monotonic_ns(self) -> int:
        return self.now

    async def sleep_until(self, due_ns: int) -> None:
        self.now = max(self.now, due_ns)
        await asyncio.sleep(0)


class LaggingClock(AdvancingClock):
    def __init__(self, lag_ns: int) -> None:
        super().__init__()
        self.lag_ns = lag_ns

    async def sleep_until(self, due_ns: int) -> None:
        self.now = max(self.now, due_ns + self.lag_ns)
        await asyncio.sleep(0)


class ManualClock:
    def __init__(self) -> None:
        self.now = 0
        self._waiters: list[tuple[int, asyncio.Future[None]]] = []

    def monotonic_ns(self) -> int:
        return self.now

    async def sleep_until(self, due_ns: int) -> None:
        if self.now >= due_ns:
            return
        future = asyncio.get_running_loop().create_future()
        self._waiters.append((due_ns, future))
        await future

    def advance(self, now_ns: int) -> None:
        self.now = now_ns
        waiting, self._waiters = self._waiters, []
        for due_ns, future in waiting:
            if future.done():
                continue
            if due_ns <= now_ns:
                future.set_result(None)
            else:
                self._waiters.append((due_ns, future))


class ImmediateClient:
    def __init__(self) -> None:
        self.records = []

    async def execute(self, spec, _observer):
        self.records.append(spec)
        await asyncio.sleep(0)
        return _successful_result(spec)


class SessionOutputClient(ImmediateClient):
    async def execute(self, spec, _observer):
        self.records.append(spec)
        await asyncio.sleep(0)
        return replace(_successful_result(spec), generated_text=f"answer-{spec.turn_id}")


class FailOnceSessionOutputClient(SessionOutputClient):
    async def execute(self, spec, _observer):
        self.records.append(spec)
        await asyncio.sleep(0)
        if len(self.records) == 1:
            return replace(
                _successful_result(spec),
                outcome=RequestOutcome.CLIENT_ERROR,
                generated_text="",
                error_code="forced_failure",
            )
        return replace(_successful_result(spec), generated_text=f"answer-{spec.turn_id}")


class AlwaysFailSessionOutputClient(SessionOutputClient):
    async def execute(self, spec, _observer):
        self.records.append(spec)
        await asyncio.sleep(0)
        return replace(
            _successful_result(spec),
            outcome=RequestOutcome.CLIENT_ERROR,
            generated_text="",
            error_code="forced_failure",
        )


class LargeOutputSessionClient(SessionOutputClient):
    async def execute(self, spec, _observer):
        self.records.append(spec)
        await asyncio.sleep(0)
        return replace(_successful_result(spec), generated_text="sensitive-output-" * 100)


class RateTrackingClient(ImmediateClient):
    def __init__(self, clock) -> None:
        super().__init__()
        self.clock = clock
        self.dispatch_times = []

    async def execute(self, spec, _observer):
        self.records.append(spec)
        self.dispatch_times.append(self.clock.now)
        await asyncio.sleep(0)
        return _successful_result(spec)


class InstantRateTrackingClient(RateTrackingClient):
    async def execute(self, spec, _observer):
        self.records.append(spec)
        self.dispatch_times.append(self.clock.now)
        return _successful_result(spec)


class FirstOutputClient(ImmediateClient):
    async def execute(self, spec, observer):
        self.records.append(spec)
        observer.on_first_output(3)
        await asyncio.sleep(0)
        return _successful_result(spec)


class BlockingClient:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = 0
        self.records = []

    async def execute(self, spec, _observer):
        self.records.append(spec)
        self.started.set()
        try:
            await self.release.wait()
            return _successful_result(spec)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise


class ChunkCancellationClient:
    def __init__(self, offsets=(2,)) -> None:
        self.offsets = offsets
        self.records = []
        self.observed_offsets = []
        self.cancelled_attempts = []

    async def execute(self, spec, observer):
        self.records.append(spec)
        observer.on_transport_handoff()
        observer.on_first_output(self.offsets[0])
        for offset in self.offsets:
            observer.on_token(offset)
            observer.on_output_chunk(offset)
            self.observed_offsets.append(offset)
            await asyncio.sleep(0.001)
        await asyncio.Future()

    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        return CancellationPropagation(accepted=True, mode=CancellationPropagationMode.LOCAL_ONLY)


class CancelOnceThenSucceedClient(ChunkCancellationClient):
    async def execute(self, spec, observer):
        if self.records:
            self.records.append(spec)
            observer.on_transport_handoff()
            return _successful_result(spec)
        return await super().execute(spec, observer)


class NonStreamingTimedCancellationClient:
    def __init__(self, clock, *, complete=False) -> None:
        self.clock = clock
        self.complete = complete
        self.records = []
        self.cancelled_attempts = []
        self.cancelled = asyncio.Event()

    async def execute(self, spec, observer):
        self.records.append(spec)
        observer.on_transport_handoff()
        if self.complete:
            return _successful_result(spec)
        await self.cancelled.wait()
        return replace(
            _successful_result(spec),
            outcome=RequestOutcome.CANCELLED,
            error_code="response-stream-policy",
        )

    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        self.cancelled.set()
        return CancellationPropagation(accepted=True, mode=CancellationPropagationMode.LOCAL_ONLY)


class DelayedHandoffTimedCancellationClient(NonStreamingTimedCancellationClient):
    def __init__(self, clock) -> None:
        super().__init__(clock)
        self.allow_handoff = asyncio.Event()

    async def execute(self, spec, observer):
        self.records.append(spec)
        await self.allow_handoff.wait()
        observer.on_transport_handoff()
        await self.cancelled.wait()
        return replace(
            _successful_result(spec),
            outcome=RequestOutcome.CANCELLED,
            error_code="response-stream-policy",
        )


class RejectingCancellationClient(NonStreamingTimedCancellationClient):
    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        return CancellationPropagation(accepted=False, diagnostic="upstream rejected cancellation")


class RaisingCancellationClient(NonStreamingTimedCancellationClient):
    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        raise RuntimeError("secret response body")


class DiagnosticCancellationClient(NonStreamingTimedCancellationClient):
    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        self.cancelled.set()
        return CancellationPropagation(
            accepted=True,
            mode=CancellationPropagationMode.LOCAL_ONLY,
            diagnostic="RuntimeError (details redacted)",
        )


class UnsafeDiagnosticCancellationClient(DiagnosticCancellationClient):
    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        self.cancelled.set()
        return CancellationPropagation(
            accepted=True,
            mode=CancellationPropagationMode.LOCAL_ONLY,
            diagnostic="response body contains bearer credential",
        )


class OpaqueDiagnosticCancellationClient(DiagnosticCancellationClient):
    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        self.cancelled.set()
        return CancellationPropagation(
            accepted=True,
            mode=CancellationPropagationMode.LOCAL_ONLY,
            diagnostic="opaque-upstream-token-should-not-persist",
        )


class CollidingCancellationClient:
    def __init__(self, clock, chunk_due_ns=10) -> None:
        self.clock = clock
        self.chunk_due_ns = chunk_due_ns
        self.observed_chunks = 0
        self.cancelled = asyncio.Event()

    async def execute(self, spec, observer):
        observer.on_transport_handoff()
        await self.clock.sleep_until(self.chunk_due_ns)
        observer.on_first_output(self.chunk_due_ns)
        observer.on_token(self.chunk_due_ns)
        observer.on_output_chunk(self.chunk_due_ns)
        self.observed_chunks += 1
        await self.cancelled.wait()
        return replace(
            _successful_result(spec),
            outcome=RequestOutcome.CANCELLED,
            error_code="response-stream-policy",
        )

    async def cancel(self, _attempt_id: str):
        self.cancelled.set()
        return CancellationPropagation(accepted=True, mode=CancellationPropagationMode.LOCAL_ONLY)


class CompletingAtClient:
    def __init__(self, clock, completed_offset_ns: int) -> None:
        self.clock = clock
        self.completed_offset_ns = completed_offset_ns
        self.cancelled_attempts = []

    async def execute(self, spec, observer):
        observer.on_transport_handoff()
        await self.clock.sleep_until(self.completed_offset_ns)
        return replace(
            _successful_result(spec),
            completed_offset_ns=self.completed_offset_ns,
        )

    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        return CancellationPropagation(accepted=True, mode=CancellationPropagationMode.LOCAL_ONLY)


class IsolatedCancellationClient:
    def __init__(self) -> None:
        self.cancelled_attempts = []

    async def execute(self, spec, observer):
        observer.on_transport_handoff()
        if spec.source_request_id == "source-0":
            observer.on_first_output(1)
            observer.on_token(1)
            observer.on_output_chunk(1)
            await asyncio.Future()
        return _successful_result(spec)

    async def cancel(self, attempt_id: str):
        self.cancelled_attempts.append(attempt_id)
        return CancellationPropagation(accepted=True, mode=CancellationPropagationMode.LOCAL_ONLY)


class SamplingCancellationClient:
    def __init__(self) -> None:
        self.observed = {}

    async def execute(self, spec, observer):
        observer.on_transport_handoff()
        offsets = self.observed.setdefault(spec.source_request_id, [])
        observer.on_first_output(1)
        for offset in range(1, 9):
            observer.on_token(offset)
            observer.on_output_chunk(offset)
            offsets.append(offset)
            await asyncio.sleep(0.001)
        await asyncio.Future()

    async def cancel(self, _attempt_id: str):
        return CancellationPropagation(accepted=True, mode=CancellationPropagationMode.LOCAL_ONLY)


class BatchedChunkCancellationClient:
    def __init__(self) -> None:
        self.generated = None

    async def execute(self, spec, observer):
        observer.on_transport_handoff()
        state = ResponseEventAccumulator(completed=0)
        state.consume(
            [TextDelta("first", 1), TextDelta("second", 2)],
            observer,
        )
        self.generated = list(state.generated)
        await asyncio.Future()

    async def cancel(self, _attempt_id):
        return CancellationPropagation(accepted=True, mode=CancellationPropagationMode.LOCAL_ONLY)


class PartialResultCancellationClient:
    async def execute(self, spec, observer):
        observer.on_transport_handoff()
        observer.on_first_output(1)
        observer.on_token(1)
        observer.on_output_chunk(1)
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            return replace(
                _successful_result(spec),
                outcome=RequestOutcome.CANCELLED,
                first_output_offset_ns=1,
                token_offsets_ns=(1,),
                generated_text="partial",
            )

    async def cancel(self, _attempt_id):
        return CancellationPropagation(accepted=False)


class CompletionDuringPropagationClient:
    def __init__(self) -> None:
        self.complete = asyncio.Event()
        self.propagation_started = asyncio.Event()
        self.release_propagation = asyncio.Event()

    async def execute(self, spec, observer):
        observer.on_transport_handoff()
        await self.complete.wait()
        return replace(_successful_result(spec), completed_offset_ns=10)

    async def cancel(self, _attempt_id):
        self.propagation_started.set()
        self.complete.set()
        await self.release_propagation.wait()
        return CancellationPropagation(accepted=False)


class FailingBlockingClient(BlockingClient):
    async def execute(self, spec, observer):
        result = await super().execute(spec, observer)
        return replace(
            result,
            outcome=RequestOutcome.CLIENT_ERROR,
            error_code="forced_failure",
        )


class CoordinatedCancellationClient:
    def __init__(self, expected: int) -> None:
        self.expected = expected
        self.records = []
        self.started = asyncio.Event()
        self.all_cancelled = asyncio.Event()
        self.release_cleanup = asyncio.Event()
        self.cancelled_request_ids: list[str] = []

    async def execute(self, spec, _observer):
        self.records.append(spec)
        if len(self.records) == self.expected:
            self.started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.cancelled_request_ids.append(spec.request_id)
            if len(self.cancelled_request_ids) == self.expected:
                self.all_cancelled.set()
            await self.release_cleanup.wait()
            raise


class FirstCompletesSecondBlocksClient:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self._count = 0
        self.cancelled = 0

    async def execute(self, spec, _observer):
        self._count += 1
        if self._count == 2:
            self.started.set()
        await self.started.wait()
        if spec.source_request_id == "source-0":
            return _successful_result(spec)
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise


class CoordinatedCompletionClient:
    def __init__(self, expected: int) -> None:
        self.expected = expected
        self.records = []
        self.started = asyncio.Event()

    async def execute(self, spec, _observer):
        self.records.append(spec)
        if len(self.records) == self.expected:
            self.started.set()
        await self.started.wait()
        return _successful_result(spec)


class FirstControlledThenImmediateClient(ImmediateClient):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self._first = None

    async def execute(self, spec, _observer):
        self.records.append(spec)
        if len(self.records) > 1:
            return _successful_result(spec)
        future = asyncio.get_running_loop().create_future()
        self._first = (spec, future)
        self.started.set()
        return await future

    def complete_first(self) -> None:
        spec, future = self._first
        future.set_result(_successful_result(spec))


class FirstImmediateSecondControlledClient(ImmediateClient):
    def __init__(self, *, fail_second: bool = False) -> None:
        super().__init__()
        self.fail_second = fail_second
        self.second_started = asyncio.Event()
        self._release_second = asyncio.Event()

    async def execute(self, spec, _observer):
        self.records.append(spec)
        if len(self.records) != 2:
            await asyncio.sleep(0)
            return _successful_result(spec)
        self.second_started.set()
        await self._release_second.wait()
        result = _successful_result(spec)
        return (
            replace(
                result,
                outcome=RequestOutcome.CLIENT_ERROR,
                error_code="forced_failure",
            )
            if self.fail_second
            else result
        )

    def complete_second(self) -> None:
        self._release_second.set()


class StepClient(ImmediateClient):
    def __init__(self, clock, step_ns: int) -> None:
        super().__init__()
        self.clock = clock
        self.step_ns = step_ns

    async def execute(self, spec, _observer):
        self.records.append(spec)
        self.clock.advance(self.clock.now + self.step_ns)
        await asyncio.sleep(0)
        return _successful_result(spec)


class ReverseFirstPairClient:
    def __init__(self) -> None:
        self.records = []
        self.completion_order: list[str] = []
        self._waiting: list[tuple[object, asyncio.Future[RequestResult]]] = []

    async def execute(self, spec, observer):
        self.records.append(spec)
        if len(self.records) > 2:
            self.completion_order.append(spec.source_request_id)
            return _successful_result(spec)

        future = asyncio.get_running_loop().create_future()
        self._waiting.append((spec, future))
        if len(self._waiting) == 2:
            for waiting_spec, waiting_future in reversed(self._waiting):
                waiting_future.set_result(_successful_result(waiting_spec))
        result = await future
        self.completion_order.append(spec.source_request_id)
        return result


class RecordingPolicy:
    def __init__(self, delegate: ResolvedSchedulingPolicy) -> None:
        self._delegate = delegate
        self.snapshots = []
        self.commands = []

    @property
    def arrival_mode(self) -> ArrivalMode:
        return self._delegate.arrival_mode

    def next_arrival_ns(self, candidate=None) -> int:
        return self._delegate.next_arrival_ns(candidate)

    def session_candidate_due_ns(self, candidate) -> int:
        return self._delegate.session_candidate_due_ns(candidate)

    @property
    def session_options(self):
        return self._delegate.session_options

    @property
    def retry_plan(self):
        return self._delegate.retry_plan

    def manifest(self):
        return self._delegate.manifest()

    def build_session_input(self, state, turn):
        return self._delegate.build_session_input(state, turn)

    def absorb_session_result(self, state, turn, result) -> None:
        self._delegate.absorb_session_result(state, turn, result)

    def session_think_time_ns(self, current, next_turn, result) -> int:
        return self._delegate.session_think_time_ns(current, next_turn, result)

    def offer_session_reselection(self, candidate) -> None:
        self._delegate.offer_session_reselection(candidate)

    def offer_session_preference(self, candidate) -> None:
        self._delegate.offer_session_preference(candidate)

    def commit_ready_selection(self, candidate) -> None:
        self._delegate.commit_ready_selection(candidate)

    def decide(self, snapshot):
        self.snapshots.append(snapshot)
        command = self._delegate.decide(snapshot)
        self.commands.append(command)
        return command


class CapacityPolicyStub:
    arrival_mode = ArrivalMode.CAPACITY
    retry_plan = None

    def offer_session_reselection(self, _candidate) -> None:
        pass

    def offer_session_preference(self, _candidate) -> None:
        pass

    def commit_ready_selection(self, _candidate) -> None:
        pass


def _successful_result(spec) -> RequestResult:
    return RequestResult(
        spec=spec,
        outcome=RequestOutcome.SUCCESS,
        scheduled_offset_ns=1,
        started_offset_ns=2,
        first_output_offset_ns=3,
        completed_offset_ns=4,
        prompt_tokens=1,
        completion_tokens=2,
    )


def _fixed_concurrency_trial(
    feed,
    policy,
    *,
    concurrency: int = 2,
    duration_ns: int | None = None,
    drain_timeout_ns: int = 1_000_000_000,
    cancellation=None,
) -> TrialInput:
    max_units, max_bytes = 3, 1234
    return TrialInput(
        run_id="run",
        trial_id="trial",
        feed=feed,
        policy=policy,
        duration_ns=duration_ns,
        drain_timeout_ns=drain_timeout_ns,
        limits=TrialLimits(
            max_in_flight=concurrency,
            max_active_sessions=0,
            max_buffered_units=max_units,
            max_buffered_bytes=max_bytes,
            max_context_bytes=0,
        ),
        cancellation_plan=CancellationPlan(cancellation, 2024, "trial")
        if cancellation is not None
        else None,
    )


@pytest.mark.asyncio
async def test_chunk_cancellation_records_threshold_chunk_before_cancelling_attempt() -> None:
    client = ChunkCancellationClient((1, 2, 3))
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 2}}
    )

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(concurrency=1),
            concurrency=1,
            cancellation=policy,
        )
    )

    assert client.cancelled_attempts == ["attempt-1"]
    cancelled = [
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    ]
    assert len(cancelled) == 1
    assert cancelled[0].outcome is RequestOutcome.CANCELLED
    assert cancelled[0].error_code == "response-stream-policy"
    assert cancelled[0].error_message == "chunk threshold reached"
    assert client.observed_offsets == [1, 2]
    assert summary.total == summary.failed == summary.attempts == 1


@pytest.mark.asyncio
async def test_independent_policy_cancellation_retries_one_logical_request() -> None:
    client = CancelOnceThenSucceedClient((1,))
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1", "attempt-2"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(
                concurrency=1,
                retry=_request_retry("response-stream-policy"),
            ),
            concurrency=1,
            cancellation=policy,
        )
    )

    assert [spec.request_id for spec in client.records] == ["logical-1", "logical-1"]
    assert [spec.attempt_id for spec in client.records] == ["attempt-1", "attempt-2"]
    assert [
        type(event.payload)
        for event in events
        if isinstance(event.payload, (RequestCancelled, RequestRetried, RequestCompleted))
    ] == [RequestCancelled, RequestRetried, RequestCompleted]
    assert summary.total == summary.succeeded == 1
    assert summary.failed == 0
    assert summary.attempts == 2


@pytest.mark.asyncio
async def test_cancellation_qualification_persists_retry_history_and_projects_logical_success(
    tmp_path,
) -> None:
    """Exercise cancellation, retry, durable facts, and headline metrics together."""
    database = ResultDatabase(tmp_path / "qualification.db")
    facts = PersistedFactIngestion(database, batch_size=1, flush_interval_s=0.01)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    await facts.start()
    client = CancelOnceThenSucceedClient((1,))
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )
    publisher = EventPublisher(
        facts.ingest,
        id_factory=iter(f"event-{index}" for index in range(30)).__next__,
        monotonic_ns=lambda: 0,
    )

    summary = await LoadEngine(
        client,
        publisher,
        id_factory=iter(["logical-1", "attempt-1", "attempt-2"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(
                concurrency=1,
                retry=_request_retry("response-stream-policy"),
            ),
            concurrency=1,
            cancellation=policy,
        )
    )
    await facts.close()

    with sqlite3.connect(database.path) as connection:
        attempts = connection.execute(
            "SELECT attempt_id, outcome, error_code, cancellation_trigger, "
            "retry_of_attempt_id FROM request_results ORDER BY attempt_id"
        ).fetchall()
        logical = connection.execute(
            "SELECT outcome, attempt_count, retry_count, terminal_attempt_id "
            "FROM logical_requests WHERE request_id='logical-1'"
        ).fetchone()
    projected = TrialProjection(database).project(TrialProjectionRequest("trial", 1_000_000_000))

    assert attempts == [
        ("attempt-1", "cancelled", "response-stream-policy", "chunk", None),
        ("attempt-2", "success", None, None, "attempt-1"),
    ]
    assert logical == ("success", 2, 1, "attempt-2")
    assert summary.succeeded == 1
    assert summary.attempts == 2
    assert projected.succeeded == 1
    assert projected.policy_cancelled == 1
    assert projected.cancelled == 0
    assert projected.e2e.count == 1


@pytest.mark.asyncio
async def test_independent_retry_backoff_is_not_dropped_after_source_exhaustion() -> None:
    client = CancelOnceThenSucceedClient((1,))
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )

    summary = await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1", "attempt-2"]).__next__,
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(
                concurrency=1,
                retry=_request_retry(
                    "response-stream-policy",
                    backoff={"distribution": "constant", "value": "10ns"},
                ),
            ),
            concurrency=1,
            cancellation=policy,
        )
    )

    assert [spec.attempt_id for spec in client.records] == ["attempt-1", "attempt-2"]
    assert summary.total == summary.succeeded == 1
    assert summary.attempts == 2


@pytest.mark.asyncio
async def test_session_policy_cancellation_retries_without_absorbing_partial_output() -> None:
    client = ChunkCancellationClient((1,))
    events = []
    cancellation = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )
    policy = _recording_fixed_active_sessions_policy(
        active_sessions=1,
        context=AppendActualOutputPolicy(),
        retry=_request_retry("response-stream-policy"),
        session_options=SessionExecutionOptions(),
    )

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["session-1", "logical-1", "attempt-1", "attempt-2"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=1),
            policy,
            active_sessions=1,
            max_in_flight=1,
            cancellation=cancellation,
        )
    )

    assert len(client.records) == 2
    assert client.records[0].request_id == client.records[1].request_id
    assert client.records[0].attempt_id != client.records[1].attempt_id
    assert summary.total == summary.failed == 1
    assert summary.attempts == 2
    assert summary.sessions_failed == 1
    assert not any(isinstance(event.payload, SessionCompleted) for event in events)
    cancelled = [event.payload for event in events if isinstance(event.payload, RequestCancelled)]
    assert [payload.logical_terminal for payload in cancelled] == [False, True]


@pytest.mark.asyncio
async def test_chunk_cancellation_stops_later_output_from_same_decoder_batch() -> None:
    client = BatchedChunkCancellationClient()
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )

    await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(concurrency=1),
            concurrency=1,
            cancellation=policy,
        )
    )

    assert client.generated == ["first"]


def test_chunk_before_later_completion_in_one_batch_still_selects_cancellation() -> None:
    state = ResponseEventAccumulator(completed=0)
    callback_offsets = []

    class Observer:
        def on_first_output(self, _offset_ns):
            pass

        def on_token(self, _offset_ns):
            pass

        def on_output_chunk(self, offset_ns):
            callback_offsets.append(offset_ns)
            return True

    state.consume(
        [TextDelta("first", 1), ResponseCompleted(2)],
        Observer(),
    )

    assert callback_offsets == [1]
    assert state.generated == ["first"]
    assert state.completed == 0


@pytest.mark.asyncio
async def test_non_streaming_time_cancellation_starts_at_transport_handoff() -> None:
    clock = ManualClock()
    client = NonStreamingTimedCancellationClient(clock)
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )

    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if client.records and clock._waiters:
            break
    assert client.records
    clock.advance(10)
    summary = await asyncio.wait_for(task, timeout=1)

    assert client.cancelled_attempts == ["attempt-1"]
    assert summary.failed == 1


@pytest.mark.asyncio
async def test_time_cancellation_excludes_pre_transport_request_preparation() -> None:
    clock = ManualClock()
    client = DelayedHandoffTimedCancellationClient(clock)
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if client.records:
            break
    assert client.records

    clock.advance(100)
    await asyncio.sleep(0)
    assert client.cancelled_attempts == []
    assert all(due_ns != 110 for due_ns, _future in clock._waiters)

    client.allow_handoff.set()
    for _ in range(20):
        await asyncio.sleep(0)
        if any(due_ns == 110 for due_ns, _future in clock._waiters):
            break
    assert any(due_ns == 110 for due_ns, _future in clock._waiters)
    clock.advance(109)
    await asyncio.sleep(0)
    assert client.cancelled_attempts == []
    clock.advance(110)
    summary = await asyncio.wait_for(task, timeout=1)

    assert client.cancelled_attempts == ["attempt-1"]
    assert summary.failed == 1


@pytest.mark.asyncio
async def test_propagation_rejection_remains_policy_cancellation() -> None:
    clock = ManualClock()
    client = RejectingCancellationClient(clock)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if client.records and clock._waiters:
            break
    clock.advance(10)
    summary = await asyncio.wait_for(task, timeout=1)

    results = [
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    ]
    assert len(results) == 1
    assert results[0].error_code == "response-stream-policy"
    assert results[0].error_message == ("time threshold reached; cancellation propagation rejected")
    assert summary.remaining_attempt_tasks == summary.remaining_timer_references == 0


@pytest.mark.asyncio
async def test_propagation_exception_remains_redacted_policy_cancellation() -> None:
    clock = ManualClock()
    client = RaisingCancellationClient(clock)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if clock._waiters:
            break
    clock.advance(10)
    await asyncio.wait_for(task, timeout=1)

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_code == "response-stream-policy"
    assert result.error_message == (
        "time threshold reached; cancellation propagation failed: RuntimeError (details redacted)"
    )


@pytest.mark.asyncio
async def test_redacted_propagation_diagnostic_is_preserved() -> None:
    clock = ManualClock()
    client = DiagnosticCancellationClient(clock)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if clock._waiters:
            break
    clock.advance(10)
    await asyncio.wait_for(task, timeout=1)

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_message == ("time threshold reached; RuntimeError (details redacted)")


@pytest.mark.asyncio
async def test_untrusted_propagation_diagnostic_is_redacted_at_consumption_boundary() -> None:
    clock = ManualClock()
    client = UnsafeDiagnosticCancellationClient(clock)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if clock._waiters:
            break
    clock.advance(10)
    await asyncio.wait_for(task, timeout=1)

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_message == ("time threshold reached; RuntimeError (details redacted)")


@pytest.mark.asyncio
async def test_opaque_propagation_diagnostic_is_redacted_at_consumption_boundary() -> None:
    clock = ManualClock()
    client = OpaqueDiagnosticCancellationClient(clock)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if clock._waiters:
            break
    clock.advance(10)
    await asyncio.wait_for(task, timeout=1)

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_message == ("time threshold reached; RuntimeError (details redacted)")


@pytest.mark.asyncio
@pytest.mark.parametrize("completed_offset_ns", [5, 10])
async def test_completed_attempt_wins_earlier_or_same_time_cancel(
    completed_offset_ns,
) -> None:
    clock = ManualClock()
    client = CompletingAtClient(clock, completed_offset_ns)
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    events = []

    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if len(clock._waiters) == 2:
            break
    clock.advance(10)
    summary = await asyncio.wait_for(task, timeout=1)

    assert client.cancelled_attempts == []
    assert summary.succeeded == 1
    assert any(isinstance(event.payload, RequestCompleted) for event in events)


@pytest.mark.asyncio
async def test_later_completion_loses_when_timer_and_execution_are_both_done() -> None:
    clock = ManualClock()
    client = CompletingAtClient(clock, completed_offset_ns=11)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if len(clock._waiters) == 2:
            break
    clock.advance(11)
    summary = await asyncio.wait_for(task, timeout=1)

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_message == "time threshold reached"
    assert summary.failed == 1


@pytest.mark.asyncio
async def test_same_time_completion_during_propagation_still_wins() -> None:
    clock = ManualClock()
    client = CompletionDuringPropagationClient()
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if clock._waiters:
            break
    clock.advance(10)
    await client.propagation_started.wait()
    client.release_propagation.set()
    summary = await asyncio.wait_for(task, timeout=1)

    assert summary.succeeded == 1
    assert any(isinstance(event.payload, RequestCompleted) for event in events)
    assert not any(isinstance(event.payload, RequestCancelled) for event in events)


@pytest.mark.asyncio
async def test_local_cancellation_preserves_partial_protocol_result() -> None:
    client = PartialResultCancellationClient()
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )

    await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(concurrency=1),
            concurrency=1,
            cancellation=policy,
        )
    )

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.first_output_offset_ns == 1
    assert result.token_offsets_ns == (1,)
    assert result.generated_text == "partial"


@pytest.mark.asyncio
async def test_chunk_wins_indistinguishable_chunk_time_collision_and_cleans_tasks() -> None:
    clock = ManualClock()
    client = CollidingCancellationClient(clock)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {
            "chunk": {"distribution": "constant", "value": 1},
            "time": {"distribution": "constant", "value": "10ns"},
        }
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if len(clock._waiters) >= 2:
            break
    clock.advance(10)
    summary = await asyncio.wait_for(task, timeout=1)

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_message == "chunk threshold reached"
    assert summary.failed == 1
    assert summary.remaining_attempt_tasks == 0
    assert summary.remaining_timer_references == 0


@pytest.mark.asyncio
async def test_combined_cancellation_uses_chunk_when_chunk_is_first() -> None:
    client = ChunkCancellationClient((5, 6))
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {
            "chunk": {"distribution": "constant", "value": 1},
            "time": {"distribution": "constant", "value": "50ns"},
        }
    )

    await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(concurrency=1),
            concurrency=1,
            cancellation=policy,
        )
    )

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_message == "chunk threshold reached"
    assert client.observed_offsets == [5]


@pytest.mark.asyncio
async def test_combined_cancellation_uses_time_before_later_chunk() -> None:
    clock = ManualClock()
    client = CollidingCancellationClient(clock, chunk_due_ns=20)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {
            "chunk": {"distribution": "constant", "value": 1},
            "time": {"distribution": "constant", "value": "10ns"},
        }
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if len(clock._waiters) == 2:
            break
    clock.advance(10)
    summary = await asyncio.wait_for(task, timeout=1)

    result = next(
        event.payload.result for event in events if isinstance(event.payload, RequestCancelled)
    )
    assert result.error_message == "time threshold reached"
    assert client.observed_chunks == 0
    assert summary.remaining_attempt_tasks == summary.remaining_timer_references == 0


@pytest.mark.asyncio
async def test_policy_cancellation_applies_during_warmup() -> None:
    clock = ManualClock()
    client = NonStreamingTimedCancellationClient(clock)
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "10ns"}}
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(
                events.append,
                monotonic_ns=lambda: clock.now,
                default_phase=RunPhase.WARMUP,
            ),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                cancellation=policy,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if clock._waiters:
            break
    clock.advance(10)
    summary = await asyncio.wait_for(task, timeout=1)

    cancelled = [event for event in events if isinstance(event.payload, RequestCancelled)]
    assert len(cancelled) == 1
    assert cancelled[0].phase is RunPhase.WARMUP
    assert summary.cancelled == summary.failed == 1


@pytest.mark.asyncio
async def test_policy_cancellation_does_not_affect_concurrent_request() -> None:
    client = IsolatedCancellationClient()
    events = []
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-0", "attempt-0", "logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(2),
            _recording_fixed_concurrency_policy(concurrency=2),
            concurrency=2,
            cancellation=policy,
        )
    )

    assert len(client.cancelled_attempts) == 1
    assert summary.succeeded == summary.failed == 1
    assert len([event for event in events if isinstance(event.payload, RequestCancelled)]) == 1
    assert len([event for event in events if isinstance(event.payload, RequestCompleted)]) == 1


@pytest.mark.asyncio
async def test_cancellation_draws_are_stable_across_ids_and_concurrency() -> None:
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "uniform", "min": 1, "max": 8}}
    )

    async def run(concurrency, id_prefix):
        client = SamplingCancellationClient()
        await LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
            id_factory=iter(f"{id_prefix}-{index}" for index in range(40)).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(8),
                _recording_fixed_concurrency_policy(concurrency=concurrency),
                concurrency=concurrency,
                cancellation=policy,
            )
        )
        return {
            source_request_id: len(offsets)
            for source_request_id, offsets in client.observed.items()
        }

    serial = await run(1, "serial")
    concurrent = await run(3, "concurrent")

    assert serial == concurrent
    assert len(serial) == 8


@pytest.mark.asyncio
async def test_request_rate_cancellation_releases_attempt_timer_and_permit_references() -> None:
    client = ChunkCancellationClient()
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )

    summary = await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_request_rate_policy(request_rate=10),
            concurrency=1,
            cancellation=policy,
        )
    )

    assert summary.remaining_attempt_tasks == 0
    assert summary.remaining_timer_references == 0


@pytest.mark.asyncio
async def test_policy_cancellation_finishes_response_observer() -> None:
    class TrackingObserver:
        def __init__(self) -> None:
            self.finished = asyncio.Event()

        def on_first_output(self, _offset_ns):
            pass

        def on_token(self, _offset_ns):
            pass

        async def finish(self):
            self.finished.set()

        async def cancel(self):
            pass

    client = ChunkCancellationClient()
    observer = TrackingObserver()
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )

    await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
        response_observers=(
            PluginActivation(
                name="tracking-cancellation",
                plugin="tracking-cancellation",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("response-observer",),
                factory=lambda _context: observer,
            ),
        ),
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(concurrency=1),
            concurrency=1,
            cancellation=policy,
        )
    )

    assert observer.finished.is_set()


def _recording_fixed_concurrency_policy(
    concurrency: int = 2, admission=None, retry=None
) -> RecordingPolicy:
    unused = NotApplicablePolicy("test")
    resolved = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="fixed-concurrency",
                plugin="fixed-concurrency",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        CapacityArrival(concurrency),
        admission or AlwaysAdmit(),
        unused,
        unused,
        unused,
        unused,
        retry_plan=retry,
    )
    return RecordingPolicy(resolved)


def _recording_fixed_active_sessions_policy(
    active_sessions: int = 2,
    *,
    think_time=None,
    context=None,
    error_policy=None,
    retry=None,
    session_options=None,
) -> RecordingPolicy:
    unused = NotApplicablePolicy("test")
    resolved = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="fixed-active-sessions",
                plugin="fixed-active-sessions",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        CapacityArrival(active_sessions),
        unused,
        ReadySelectionPolicy(ReadyDispatch.ROUND_ROBIN),
        think_time or ZeroThinkTime(),
        context or RecordedContextPolicy(),
        error_policy or SessionErrorPolicy(),
        max_active_sessions=active_sessions,
        session_options=session_options or SessionExecutionOptions(),
        retry_plan=retry,
    )
    return RecordingPolicy(resolved)


def _recording_session_request_rate_policy(
    *,
    request_rate: float = 2,
    active_sessions: int = 2,
    think_time=None,
    admission=None,
    context=None,
    error_policy=None,
    retry=None,
    ready_selection: ReadyDispatch = ReadyDispatch.ROUND_ROBIN,
    global_seed: int = 7,
    session_options=None,
) -> RecordingPolicy:
    randomness = SchedulingRandomness(global_seed, "trial")
    resolved = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="session-request-rate",
                plugin="session-request-rate",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        RequestRateArrival(
            request_rate,
            arrival=ArrivalKind.DETERMINISTIC,
            randomness=randomness,
        ),
        admission
        or WeightedReadyVsNewAdmission(
            ready_weight=1,
            new_session_weight=1,
            randomness=randomness,
        ),
        ReadySelectionPolicy(ready_selection, randomness=randomness),
        think_time or ZeroThinkTime(),
        context or RecordedContextPolicy(),
        error_policy or SessionErrorPolicy(),
        max_active_sessions=active_sessions,
        session_options=session_options or SessionExecutionOptions(),
        randomness=randomness,
        retry_plan=retry,
    )
    return RecordingPolicy(resolved)


def _request_retry(*reasons: str, max_retries: int = 1, backoff=None) -> RequestRetryPlan:
    config = RequestRetryConfig.model_validate(
        {
            "max_retries": max_retries,
            "reasons": reasons,
            **({} if backoff is None else {"backoff": backoff}),
        }
    )
    return RequestRetryPlan(config, 2024, "trial")


def _fixed_active_sessions_trial(
    feed,
    policy,
    *,
    active_sessions: int = 2,
    max_in_flight: int = 2,
    duration_ns: int | None = None,
    drain_timeout_ns: int = 1_000_000_000,
    session_supply_count: int | None = None,
    session_supply_cycle: bool = False,
    cancellation=None,
) -> TrialInput:
    max_units, max_bytes = 3, 1234
    return TrialInput(
        run_id="run",
        trial_id="trial",
        feed=feed,
        policy=policy,
        duration_ns=duration_ns,
        drain_timeout_ns=drain_timeout_ns,
        limits=TrialLimits(
            max_in_flight=max_in_flight,
            max_active_sessions=active_sessions,
            max_buffered_units=max_units,
            max_buffered_bytes=max_bytes,
            max_context_bytes=1234,
            session_supply_count=session_supply_count,
            session_supply_cycle=session_supply_cycle,
        ),
        cancellation_plan=CancellationPlan(cancellation, 2024, "trial")
        if cancellation is not None
        else None,
    )


def _recording_request_rate_policy(
    *,
    request_rate: float,
    arrival: ArrivalKind = ArrivalKind.DETERMINISTIC,
    burstiness: float = 1.0,
    global_seed: int = 2024,
    admission=None,
) -> RecordingPolicy:
    randomness = (
        SchedulingRandomness(global_seed, "trial")
        if arrival is not ArrivalKind.DETERMINISTIC
        else None
    )
    unused = NotApplicablePolicy("test")
    resolved = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="request-rate",
                plugin="request-rate",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        RequestRateArrival(
            request_rate,
            arrival=arrival,
            burstiness=burstiness,
            randomness=randomness,
        ),
        admission or AlwaysAdmit(),
        unused,
        unused,
        unused,
        unused,
        randomness=randomness,
    )
    return RecordingPolicy(resolved)


def _recording_historical_policy(*, time_scale: float, admission=None) -> RecordingPolicy:
    unused = NotApplicablePolicy("test")
    resolved = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="historical-replay",
                plugin="historical-replay",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        HistoricalArrival(time_scale),
        admission or AlwaysAdmit(),
        unused,
        unused,
        unused,
        unused,
    )
    return RecordingPolicy(resolved)


def _recording_session_historical_policy(
    *,
    time_scale: float,
    active_sessions: int = 2,
    think_time=None,
    session_options=None,
) -> RecordingPolicy:
    unused = NotApplicablePolicy("test")
    resolved = ResolvedSchedulingPolicy(
        (
            PluginActivation(
                name="session-historical-replay",
                plugin="session-historical-replay",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("workload-controller",),
            ),
        ),
        HistoricalArrival(time_scale),
        unused,
        ReadySelectionPolicy(ReadyDispatch.ROUND_ROBIN),
        think_time or ZeroThinkTime(),
        RecordedContextPolicy(),
        SessionErrorPolicy(),
        max_active_sessions=active_sessions,
        session_options=session_options or SessionExecutionOptions(),
    )
    return RecordingPolicy(resolved)


def _persisted_contract_case(mode: str):
    clock = AdvancingClock()
    if mode == "fixed-concurrency":
        client = ImmediateClient()
        trial = _fixed_concurrency_trial(
            RecordingFeed(2),
            _recording_fixed_concurrency_policy(concurrency=2),
            concurrency=2,
        )
        return trial, client, clock, 0
    if mode == "request-rate":
        client = RateTrackingClient(clock)
        trial = _fixed_concurrency_trial(
            RecordingFeed(2),
            _recording_request_rate_policy(request_rate=1000),
            concurrency=2,
        )
        return trial, client, clock, 0
    if mode == "historical-replay":
        client = RateTrackingClient(clock)
        trial = _fixed_concurrency_trial(
            HistoricalFeed([100, 101]),
            _recording_historical_policy(time_scale=1000),
            concurrency=2,
        )
        return trial, client, clock, 0
    if mode == "fixed-active-sessions":
        client = SessionOutputClient()
        trial = _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=2),
            _recording_fixed_active_sessions_policy(active_sessions=1),
            active_sessions=1,
            max_in_flight=1,
        )
        return trial, client, clock, 1
    if mode == "session-request-rate":
        client = InstantRateTrackingClient(clock)
        trial = _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=2),
            _recording_session_request_rate_policy(request_rate=1000, active_sessions=1),
            active_sessions=1,
            max_in_flight=1,
        )
        return trial, client, clock, 1
    raise AssertionError(f"unsupported contract mode: {mode}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    (
        "fixed-concurrency",
        "request-rate",
        "historical-replay",
        "fixed-active-sessions",
        "session-request-rate",
    ),
)
async def test_trial_seam_contract_persists_summary_events_and_attempts(
    tmp_path, mode: str
) -> None:
    trial, client, clock, expected_sessions = _persisted_contract_case(mode)
    events = []
    database = ResultDatabase(tmp_path / f"{mode}.db")
    facts = PersistedFactIngestion(database, batch_size=1)
    projection = TrialProjection(database)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind=mode,
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    facts.record_trial_scheduling(
        "trial",
        scheduling_facts=SchedulingFacts(
            SchedulingExecution.MEASURED,
            "2",
            trial.policy.manifest(),
            trial.policy.manifest().get("scheduling_policy_hash"),
        ),
    )
    await facts.start()
    publisher = EventPublisher(
        events.append,
        critical_sinks=(facts.ingest,),
        id_factory=iter(f"event-{index}" for index in range(100)).__next__,
        monotonic_ns=lambda: clock.now,
    )
    summary = await LoadEngine(
        client,
        publisher,
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(trial)
    await facts.close()
    persisted_summary = projection.project(TrialProjectionRequest("trial", max(4, clock.now)))

    with sqlite3.connect(tmp_path / f"{mode}.db") as connection:
        logical = connection.execute(
            "SELECT outcome, attempt_count, retry_count FROM logical_requests "
            "ORDER BY source_request_id"
        ).fetchall()
        linked_attempts = connection.execute(
            "SELECT COUNT(*) FROM logical_requests AS logical "
            "JOIN request_results AS attempt "
            "ON attempt.request_id=logical.request_id "
            "AND attempt.attempt_id=logical.terminal_attempt_id"
        ).fetchone()[0]
        sessions = connection.execute(
            "SELECT outcome, turns_started, turns_completed FROM session_results "
            "ORDER BY source_unit_id"
        ).fetchall()
        e2e_count = connection.execute(
            "SELECT value FROM metric_points "
            "WHERE scope='trial' AND window='overall' "
            "AND metric='e2e' AND statistic='n'"
        ).fetchone()[0]

    completed = [event.payload for event in events if isinstance(event.payload, RequestCompleted)]
    assert (summary.total, summary.succeeded, summary.failed, summary.attempts) == (
        2,
        2,
        0,
        2,
    )
    assert (persisted_summary.total, persisted_summary.succeeded) == (2, 2)
    assert len(completed) == len(client.records) == 2
    assert [payload.result.spec.attempt_id for payload in completed] == [
        spec.attempt_id for spec in client.records
    ]
    assert logical == [("success", 1, 0)] * 2
    assert linked_attempts == 2
    assert sessions == [("success", 2, 2)] * expected_sessions
    assert e2e_count == 2


@pytest.mark.asyncio
async def test_trial_seam_persists_deterministic_session_drain_timeout(
    tmp_path,
) -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    trial = _fixed_active_sessions_trial(
        TrialSessionFeed(1, turns=2),
        _recording_fixed_active_sessions_policy(active_sessions=1),
        active_sessions=1,
        max_in_flight=1,
        duration_ns=10,
        drain_timeout_ns=20,
    )
    database = ResultDatabase(tmp_path / "session-drain.db")
    facts = PersistedFactIngestion(database, batch_size=1)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-active-sessions",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    await facts.start()
    publisher = EventPublisher(
        events.append,
        critical_sinks=(facts.ingest,),
        id_factory=iter(f"event-{index}" for index in range(100)).__next__,
        monotonic_ns=lambda: clock.now,
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            publisher,
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(trial)
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.advance(10)
    for _ in range(20):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, TrialDraining) for event in events):
            break
    clock.advance(30)
    with pytest.raises(DrainTimeoutError):
        await asyncio.wait_for(task, timeout=1)
    await facts.close()

    with sqlite3.connect(tmp_path / "session-drain.db") as connection:
        attempt = connection.execute("SELECT outcome, phase FROM request_results").fetchone()
        logical = connection.execute(
            "SELECT outcome, attempt_count FROM logical_requests"
        ).fetchone()
        session = connection.execute(
            "SELECT outcome, turns_started, turns_completed, error_code FROM session_results"
        ).fetchone()

    assert client.cancelled == 1
    assert attempt == ("cancelled", "drain")
    assert logical == ("cancelled", 1)
    assert session == ("failed", 1, 0, "drain_timeout")
    assert len([event for event in events if isinstance(event.payload, TrialDrainTimedOut)]) == 1


@pytest.mark.asyncio
async def test_session_request_rate_uses_one_global_trial_permit_stream() -> None:
    feed = TrialSessionFeed(session_count=2, turns=2)
    policy = _recording_session_request_rate_policy(request_rate=2)
    clock = AdvancingClock()
    client = InstantRateTrackingClient(clock)
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            policy,
            active_sessions=2,
            max_in_flight=2,
        )
    )

    assert client.dispatch_times == [0, 500_000_000, 1_000_000_000, 1_500_000_000]
    assert summary.total == summary.succeeded == summary.attempts == 4
    assert summary.sessions_started == summary.sessions_completed == 2
    assert summary.max_active_sessions <= 2
    assert len([event for event in events if isinstance(event.payload, PermitCreated)]) == 4
    session_commands = [
        command
        for command in policy.commands
        if isinstance(command, (ActivateSession, DispatchTurn))
    ]
    assert [type(command) for command in session_commands[:2]] == [
        ActivateSession,
        DispatchTurn,
    ]


@pytest.mark.asyncio
async def test_session_request_rate_applies_skip_before_requested_turn_limit() -> None:
    feed = TrialSessionFeed(session_count=1, turns=4)
    policy = _recording_session_request_rate_policy(
        request_rate=10,
        active_sessions=1,
        session_options=SessionExecutionOptions(
            skip_first_turn=True,
            max_request_turns=2,
        ),
    )
    clock = AdvancingClock()
    client = InstantRateTrackingClient(clock)

    summary = await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            policy,
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert [record.source_request_id for record in client.records] == [
        "session-unit-0-request-1",
        "session-unit-0-request-2",
    ]
    assert summary.total == summary.succeeded == summary.attempts == 2
    assert summary.sessions_completed == 1


@pytest.mark.asyncio
async def test_session_request_rate_terminalizes_permit_when_skip_consumes_session() -> None:
    policy = _recording_session_request_rate_policy(
        request_rate=10,
        active_sessions=1,
        session_options=SessionExecutionOptions(skip_first_turn=True),
    )
    clock = AdvancingClock()
    events = []

    summary = await LoadEngine(
        InstantRateTrackingClient(clock),
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(session_count=1, turns=1),
            policy,
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert [
        event.payload for event in events if isinstance(event.payload, (PermitCreated, PermitUnmet))
    ] == [
        PermitCreated(0),
        PermitUnmet(0, "candidate_unavailable"),
    ]
    assert summary.attempts == summary.total == 0
    assert summary.sessions_started == summary.sessions_completed == 1
    assert summary.unmet_permits == 1


@pytest.mark.asyncio
async def test_session_request_rate_retry_preserves_logical_request_identity() -> None:
    feed = TrialSessionFeed(session_count=1, turns=1)
    policy = _recording_session_request_rate_policy(
        request_rate=10,
        active_sessions=1,
        retry=_request_retry("forced_failure"),
    )
    clock = AdvancingClock()
    client = FailOnceSessionOutputClient()
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            policy,
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert [record.request_id for record in client.records] == [
        client.records[0].request_id,
        client.records[0].request_id,
    ]
    assert client.records[0].attempt_id != client.records[1].attempt_id
    assert summary.total == summary.succeeded == 1
    assert summary.attempts == 2
    assert len([event for event in events if isinstance(event.payload, PermitCreated)]) == 2


@pytest.mark.asyncio
async def test_session_request_rate_expires_permits_while_all_sessions_think() -> None:
    feed = TrialSessionFeed(session_count=1, turns=2)
    policy = _recording_session_request_rate_policy(
        request_rate=10,
        active_sessions=1,
        think_time=FixedThinkTime(0.25),
    )
    clock = AdvancingClock()
    client = InstantRateTrackingClient(clock)
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            policy,
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert client.dispatch_times == [0, 400_000_000]
    assert summary.unmet_permits == 3
    unmet = [event.payload for event in events if isinstance(event.payload, PermitUnmet)]
    assert unmet == [
        PermitUnmet(100_000_000, "all_sessions_thinking"),
        PermitUnmet(200_000_000, "all_sessions_thinking"),
        PermitUnmet(300_000_000, "all_sessions_thinking"),
    ]


@pytest.mark.asyncio
async def test_fixed_session_arrival_remains_separate_from_turn_permits() -> None:
    feed = TrialSessionFeed(session_count=2, turns=2)
    policy = _recording_session_request_rate_policy(
        request_rate=4,
        admission=FixedSessionArrivalRateAdmission(
            session_rate=1,
            arrival=ArrivalKind.DETERMINISTIC,
        ),
    )
    clock = AdvancingClock()
    clock.now = 5_000_000_000
    client = InstantRateTrackingClient(clock)
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            policy,
            active_sessions=2,
            max_in_flight=2,
        )
    )

    assert client.dispatch_times == [
        5_000_000_000,
        5_250_000_000,
        6_000_000_000,
        6_250_000_000,
    ]
    assert summary.sessions_started == summary.sessions_completed == 2
    assert [
        event.payload.due_offset_ns for event in events if isinstance(event.payload, PermitUnmet)
    ] == [500_000_000, 750_000_000]


@pytest.mark.asyncio
async def test_historical_session_starts_are_admission_facts_not_permits() -> None:
    epoch = datetime(2024, 1, 1, tzinfo=timezone.utc)
    feed = TrialSessionFeed(
        session_count=2,
        turns=2,
        historical_starts=(epoch, epoch + timedelta(seconds=1)),
    )
    policy = _recording_session_request_rate_policy(
        request_rate=4,
        admission=HistoricalSessionArrivalAdmission(time_scale=2),
    )
    clock = AdvancingClock()
    client = InstantRateTrackingClient(clock)

    summary = await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            policy,
            active_sessions=2,
            max_in_flight=2,
        )
    )

    assert client.dispatch_times == [0, 250_000_000, 500_000_000, 750_000_000]
    assert summary.sessions_started == summary.sessions_completed == 2
    assert summary.unmet_permits == 0


@pytest.mark.asyncio
async def test_session_request_rate_expires_capacity_bound_permits_without_debt() -> None:
    feed = TrialSessionFeed(session_count=1, turns=2)
    policy = _recording_session_request_rate_policy(
        request_rate=10,
        active_sessions=1,
    )
    clock = ManualClock()
    client = BlockingClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                feed,
                policy,
                active_sessions=1,
                max_in_flight=1,
            )
        )
    )

    await asyncio.wait_for(client.started.wait(), timeout=1)
    clock.advance(100_000_000)
    for _ in range(20):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, PermitUnmet) for event in events):
            break

    unmet = [event.payload for event in events if isinstance(event.payload, PermitUnmet)]
    assert unmet == [PermitUnmet(100_000_000, "max_in_flight")]

    client.release.set()
    clock.advance(200_000_000)
    summary = await asyncio.wait_for(task, timeout=1)

    assert summary.total == summary.succeeded == summary.attempts == 2
    assert summary.unmet_permits == 1
    assert summary.max_in_flight == 1


@pytest.mark.asyncio
async def test_session_request_rate_duration_stops_new_turn_attempts() -> None:
    feed = TrialSessionFeed(session_count=1, turns=3)
    policy = _recording_session_request_rate_policy(
        request_rate=10,
        active_sessions=1,
    )
    clock = AdvancingClock()
    client = InstantRateTrackingClient(clock)
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            policy,
            active_sessions=1,
            max_in_flight=1,
            duration_ns=150_000_000,
        )
    )

    assert client.dispatch_times == [0, 100_000_000]
    assert summary.total == summary.succeeded == summary.attempts == 2
    assert summary.sessions_failed == 1
    assert summary.max_timer_references == 1
    assert summary.remaining_timer_references == 0
    assert summary.remaining_session_references == 0
    failure = next(event.payload for event in events if isinstance(event.payload, SessionFailed))
    assert failure.error_code == "duration_exhausted"
    assert all(spec.scheduled_offset_ns < 150_000_000 for spec in client.records)


@pytest.mark.asyncio
async def test_session_request_rate_terminalizes_due_permit_at_boundary() -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                _recording_session_request_rate_policy(
                    request_rate=10,
                    active_sessions=1,
                ),
                active_sessions=1,
                max_in_flight=1,
                duration_ns=150_000_000,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.advance(150_000_000)
    for _ in range(20):
        await asyncio.sleep(0)
        if PermitUnmet(100_000_000, "trial_boundary") in [event.payload for event in events]:
            break
    client.release.set()
    summary = await asyncio.wait_for(task, timeout=1)

    permit_facts = [
        event.payload for event in events if isinstance(event.payload, (PermitCreated, PermitUnmet))
    ]
    assert permit_facts[-2:] == [
        PermitCreated(100_000_000),
        PermitUnmet(100_000_000, "trial_boundary"),
    ]
    assert summary.unmet_permits == 1


@pytest.mark.asyncio
async def test_weighted_session_request_rate_is_reproducible_from_seed() -> None:
    async def run_once():
        feed = TrialSessionFeed(session_count=4, turns=2)
        policy = _recording_session_request_rate_policy(
            request_rate=10,
            active_sessions=4,
            admission=WeightedReadyVsNewAdmission(
                ready_weight=1,
                new_session_weight=1,
                randomness=SchedulingRandomness(23, "trial"),
            ),
            ready_selection=ReadyDispatch.RANDOM,
            global_seed=23,
        )
        clock = AdvancingClock()
        client = InstantRateTrackingClient(clock)
        summary = await LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                feed,
                policy,
                active_sessions=4,
                max_in_flight=2,
            )
        )
        return (
            [
                (record.source_request_id, dispatched_at)
                for record, dispatched_at in zip(client.records, client.dispatch_times, strict=True)
            ],
            summary,
        )

    first_trace, first_summary = await run_once()
    second_trace, second_summary = await run_once()

    assert first_trace == second_trace
    assert first_summary == second_summary
    assert first_summary.sessions_started == first_summary.sessions_completed == 4
    assert first_summary.max_active_sessions <= 4
    assert first_summary.max_in_flight <= 2


@pytest.mark.asyncio
async def test_session_request_rate_completion_precedes_same_tick_permit() -> None:
    clock = ManualClock()
    client = FirstControlledThenImmediateClient()
    events = []
    policy = _recording_session_request_rate_policy(
        request_rate=10,
        active_sessions=1,
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                policy,
                active_sessions=1,
                max_in_flight=1,
                duration_ns=150_000_000,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.now = 100_000_000
    client.complete_first()
    for _ in range(20):
        await asyncio.sleep(0)
        if len(client.records) == 2:
            break
    clock.advance(150_000_000)
    summary = await asyncio.wait_for(task, timeout=1)

    ordered = [
        event.payload
        for event in events
        if isinstance(
            event.payload,
            (RequestCompleted, PermitCreated, RequestScheduled),
        )
    ]
    completion_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestCompleted)
        and payload.result.spec.source_request_id == "session-unit-0-request-0"
    )
    permit_index = ordered.index(PermitCreated(100_000_000))
    second_schedule_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestScheduled)
        and payload.source_request_id == "session-unit-0-request-1"
    )
    assert completion_index < permit_index < second_schedule_index
    assert [snapshot.cause for snapshot in policy.snapshots] == [
        SnapshotCause.SESSION_PERMIT,
        SnapshotCause.SESSION_PERMIT,
        SnapshotCause.ATTEMPT_COMPLETION,
        SnapshotCause.SESSION_PERMIT,
        SnapshotCause.ATTEMPT_COMPLETION,
    ]
    assert summary.total == summary.admitted == summary.attempts == 2


@pytest.mark.asyncio
async def test_session_request_rate_orders_completion_timer_new_session_and_permit() -> None:
    class FirstSessionThinkTime:
        def delay_ns(self, current, _next_turn, _result) -> int:
            return 100_000_000 if current.turn_id == "session-unit-0-turn-0" else 0

    clock = ManualClock()
    client = FirstImmediateSecondControlledClient(fail_second=True)
    events = []
    policy = _recording_session_request_rate_policy(
        request_rate=20,
        active_sessions=2,
        think_time=FirstSessionThinkTime(),
        admission=WeightedReadyVsNewAdmission(
            ready_weight=0,
            new_session_weight=1,
            randomness=SchedulingRandomness(7, "trial"),
        ),
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(3, turns=2),
                policy,
                active_sessions=2,
                max_in_flight=2,
                duration_ns=125_000_000,
            )
        )
    )
    for _ in range(30):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, SessionThinking) for event in events):
            break
    clock.advance(50_000_000)
    await asyncio.wait_for(client.second_started.wait(), timeout=1)

    client.complete_second()
    clock.advance(100_000_000)
    for _ in range(30):
        await asyncio.sleep(0)
        if any(
            isinstance(event.payload, RequestScheduled)
            and event.payload.source_request_id == "session-unit-2-request-0"
            for event in events
        ):
            break
    clock.advance(125_000_000)
    await asyncio.wait_for(task, timeout=1)

    ordered = [event.payload for event in events]
    completion_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestFailed)
        and payload.result.spec.source_request_id == "session-unit-1-request-0"
    )
    timer_ready_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, SessionReady) and payload.turn_id == "session-unit-0-turn-1"
    )
    permit_index = ordered.index(PermitCreated(100_000_000))
    replacement_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, SessionStarted) and payload.source_unit_id == "session-unit-2"
    )
    replacement_dispatch_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestScheduled)
        and payload.source_request_id == "session-unit-2-request-0"
    )
    assert (
        completion_index
        < timer_ready_index
        < permit_index
        < replacement_index
        < replacement_dispatch_index
    )


@pytest.mark.asyncio
async def test_fixed_active_sessions_run_serial_turns_with_bounded_replacement() -> None:
    feed = TrialSessionFeed(session_count=3, turns=2)
    policy = _recording_fixed_active_sessions_policy(active_sessions=2)
    client = ImmediateClient()
    events = []
    clock = AdvancingClock()
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    )

    summary = await engine.run_trial(
        _fixed_active_sessions_trial(feed, policy, active_sessions=2, max_in_flight=2)
    )

    assert summary.total == summary.succeeded == summary.attempts == 6
    assert summary.sessions_started == summary.sessions_completed == 3
    assert summary.sessions_failed == 0
    assert summary.max_active_sessions == summary.max_in_flight == 2
    assert summary.max_buffered_units == 3
    assert summary.max_buffered_mb == pytest.approx(300 / (1024 * 1024))
    assert [record.source_request_id for record in client.records] == [
        "session-unit-0-request-0",
        "session-unit-1-request-0",
        "session-unit-0-request-1",
        "session-unit-1-request-1",
        "session-unit-2-request-0",
        "session-unit-2-request-1",
    ]
    by_session = {}
    for index, record in enumerate(client.records):
        by_session.setdefault(record.session_id, []).append((index, record.turn_id))
    assert all(
        [turn for _index, turn in records] == sorted(turn for _index, turn in records)
        for records in by_session.values()
    )
    assert len([event for event in events if isinstance(event.payload, SessionStarted)]) == 3
    assert len([event for event in events if isinstance(event.payload, SessionCompleted)]) == 3
    assert len([event for event in events if isinstance(event.payload, SessionReady)]) == 6
    samples = [event.payload for event in events if isinstance(event.payload, QueueSampled)]
    assert samples
    assert all(sample.active_session_count <= 2 for sample in samples)
    assert all(sample.in_flight_count <= 2 for sample in samples)
    assert not any(isinstance(event.payload, PermitCreated) for event in events)
    assert not any(isinstance(event.payload, SessionThinking) for event in events)
    assert clock.now == 0


@pytest.mark.asyncio
async def test_session_supply_is_frozen_and_capacity_shortfall_is_diagnostic() -> None:
    feed = TrialSessionFeed(session_count=2, turns=1)
    summary = await LoadEngine(
        ImmediateClient(),
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            _recording_fixed_active_sessions_policy(active_sessions=4),
            active_sessions=4,
            max_in_flight=4,
            session_supply_count=2,
        )
    )

    assert summary.sessions_started == summary.sessions_completed == 2
    assert summary.max_active_sessions == 2
    assert summary.session_supply_exhausted is True
    assert summary.session_capacity_shortfall is True


@pytest.mark.asyncio
async def test_session_cycle_reuses_only_frozen_supply_until_trial_duration() -> None:
    feed = CyclingSessionFeed(session_count=2, turns=1)
    clock = ManualClock()
    client = StepClient(clock, step_ns=1)

    summary = await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            _recording_fixed_active_sessions_policy(active_sessions=4),
            active_sessions=4,
            max_in_flight=4,
            duration_ns=4,
            session_supply_count=2,
            session_supply_cycle=True,
        )
    )

    assert [record.source_request_id for record in client.records] == [
        "session-unit-0-request-0",
        "session-unit-1-request-0",
        "session-unit-0-request-0",
        "session-unit-1-request-0",
    ]
    assert summary.sessions_started == summary.sessions_completed == 4
    assert summary.max_active_sessions == 4
    assert summary.session_supply_exhausted is False
    assert summary.session_capacity_shortfall is False


@pytest.mark.asyncio
async def test_fixed_active_sessions_publish_one_deterministic_fact_order() -> None:
    events = []
    client = ImmediateClient()
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=2),
            _recording_fixed_active_sessions_policy(active_sessions=1),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert [type(event.payload) for event in events] == [
        SessionStarted,
        SessionReady,
        QueueSampled,
        SessionRunning,
        RequestScheduled,
        QueueSampled,
        RequestStarted,
        RequestCompleted,
        SessionReady,
        QueueSampled,
        SessionRunning,
        RequestScheduled,
        QueueSampled,
        RequestStarted,
        RequestCompleted,
        SessionCompleted,
        QueueSampled,
        PhaseChanged,
        TrialDraining,
    ]
    assert len({spec.request_id for spec in client.records}) == 2
    assert len({spec.attempt_id for spec in client.records}) == 2
    assert summary.scheduler_wait_ns > 0


@pytest.mark.asyncio
async def test_fixed_active_sessions_preserve_recorded_and_append_actual_context() -> None:
    async def run(context):
        client = SessionOutputClient()
        policy = _recording_fixed_active_sessions_policy(active_sessions=1, context=context)
        await LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                policy,
                active_sessions=1,
                max_in_flight=1,
            )
        )
        return [
            tuple((message.role, message.content) for message in spec.input.messages)
            for spec in client.records
        ]

    recorded = await run(RecordedContextPolicy())
    appended = await run(AppendActualOutputPolicy(max_bytes=1234))

    assert recorded == [
        (("user", "question-0-0"),),
        (("user", "question-0-1"),),
    ]
    assert appended == [
        (("user", "question-0-0"),),
        (
            ("user", "question-0-0"),
            ("assistant", "answer-session-unit-0-turn-0"),
            ("user", "question-0-1"),
        ),
    ]


@pytest.mark.asyncio
async def test_recorded_context_dispatches_non_chat_turn_snapshots_unchanged() -> None:
    feed = TrialSessionFeed(1, turns=2)
    snapshots = (CompletionInput("first snapshot"), CompletionInput("second snapshot"))
    for ordinal, snapshot in enumerate(snapshots):
        turn = feed._turns[("session-unit-0", ordinal)]
        feed._turns[("session-unit-0", ordinal)] = replace(
            turn,
            request=replace(turn.request, input=snapshot),
        )
    client = ImmediateClient()

    await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            _recording_fixed_active_sessions_policy(active_sessions=1),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert tuple(spec.input for spec in client.records) == snapshots


@pytest.mark.asyncio
async def test_recorded_context_dispatches_turn_scoped_swe_snapshots_unchanged() -> None:
    feed = TrialSessionFeed(1, turns=2)
    snapshots = (
        ChatInput(
            messages=(Message("system", "first system"), Message("user", "first")),
            tools=({"type": "function", "function": {"name": "first_tool"}},),
            tool_choice="required",
        ),
        ChatInput(
            messages=(
                Message("system", "second system"),
                Message("assistant", "calling", {"tool_calls": [{"id": "call-2"}]}),
                Message("tool", "result", {"tool_call_id": "call-2"}),
                Message("user", "second"),
            ),
            tools=({"type": "function", "function": {"name": "second_tool"}},),
            tool_choice={"type": "function", "function": {"name": "second_tool"}},
        ),
    )
    controls = (3, 7)
    for ordinal, (snapshot, max_output_tokens) in enumerate(zip(snapshots, controls)):
        turn = feed._turns[("session-unit-0", ordinal)]
        feed._turns[("session-unit-0", ordinal)] = replace(
            turn,
            request=replace(
                turn.request,
                input=snapshot,
                max_output_tokens=max_output_tokens,
            ),
        )
    client = ImmediateClient()

    await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            feed,
            _recording_fixed_active_sessions_policy(active_sessions=1),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert tuple(spec.input for spec in client.records) == snapshots
    assert tuple(spec.max_output_tokens for spec in client.records) == controls


@pytest.mark.asyncio
async def test_live_context_skip_does_not_invent_assistant_history() -> None:
    client = FailOnceSessionOutputClient()

    await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=2),
            _recording_fixed_active_sessions_policy(
                active_sessions=1,
                context=AppendActualOutputPolicy(max_bytes=1234),
                error_policy=SessionErrorPolicy(SessionErrorAction.SKIP_TURN),
            ),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert client.records[1].input.messages == (Message("user", "question-0-1"),)


@pytest.mark.asyncio
async def test_live_context_appends_successful_empty_output_once() -> None:
    class EmptyFirstOutputClient(SessionOutputClient):
        async def execute(self, spec, _observer):
            self.records.append(spec)
            await asyncio.sleep(0)
            return replace(
                _successful_result(spec),
                generated_text="" if len(self.records) == 1 else "second answer",
            )

    client = EmptyFirstOutputClient()

    await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=2),
            _recording_fixed_active_sessions_policy(
                active_sessions=1,
                context=AppendActualOutputPolicy(max_bytes=1234),
            ),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert client.records[1].input.messages == (
        Message("user", "question-0-0"),
        Message("assistant", ""),
        Message("user", "question-0-1"),
    )


@pytest.mark.asyncio
async def test_fixed_active_sessions_activate_same_due_timers_in_stable_order() -> None:
    clock = AdvancingClock()
    client = SessionOutputClient()
    events = []
    policy = _recording_fixed_active_sessions_policy(
        active_sessions=2, think_time=FixedThinkTime(seconds=1)
    )

    await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(100)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(2, turns=2),
            policy,
            active_sessions=2,
            max_in_flight=2,
        )
    )

    second_turn_ready = [
        event.payload.turn_id
        for event in events
        if isinstance(event.payload, SessionReady) and event.payload.turn_id.endswith("turn-1")
    ]
    assert second_turn_ready == [
        "session-unit-0-turn-1",
        "session-unit-1-turn-1",
    ]
    assert [spec.source_request_id for spec in client.records] == [
        "session-unit-0-request-0",
        "session-unit-1-request-0",
        "session-unit-0-request-1",
        "session-unit-1-request-1",
    ]
    assert not any(isinstance(event.payload, PermitCreated) for event in events)
    assert clock.now == 1_000_000_000


@pytest.mark.asyncio
async def test_fixed_active_sessions_honor_recorded_think_time_and_context_high_water() -> None:
    feed = TrialSessionFeed(1, turns=2)
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = feed._turns[("session-unit-0", 0)]
    second = feed._turns[("session-unit-0", 1)]
    feed._turns[("session-unit-0", 0)] = replace(
        first,
        request=replace(
            first.request,
            historical_created_at=origin,
            historical_completed_at=origin + timedelta(seconds=2),
        ),
    )
    feed._turns[("session-unit-0", 1)] = replace(
        second,
        request=replace(second.request, historical_created_at=origin + timedelta(seconds=5)),
    )
    clock = AdvancingClock()
    client = SessionOutputClient()
    policy = _recording_fixed_active_sessions_policy(
        active_sessions=1,
        think_time=RecordedCompletionGapThinkTime(),
        context=AppendActualOutputPolicy(max_bytes=1234),
    )

    summary = await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(_fixed_active_sessions_trial(feed, policy, active_sessions=1, max_in_flight=1))

    assert clock.now == 3_000_000_000
    assert 0 < summary.max_context_mb <= 1234 / (1024 * 1024)
    assert summary.max_active_sessions == summary.max_in_flight == 1


@pytest.mark.asyncio
async def test_fixed_active_sessions_reject_oversize_unit_with_mb_diagnostics() -> None:
    client = ImmediateClient()

    with pytest.raises(MemoryError) as captured:
        await LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, serialized_bytes=1235),
                _recording_fixed_active_sessions_policy(active_sessions=1),
                active_sessions=1,
                max_in_flight=1,
            )
        )

    message = str(captured.value)
    assert "session-unit-0" in message
    assert "observed_mb=0.001177788" in message
    assert "configured_mb=0.001176834" in message
    assert client.records == []


@pytest.mark.asyncio
async def test_fixed_active_sessions_do_not_ready_next_turn_at_duration_boundary() -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                _recording_fixed_active_sessions_policy(active_sessions=1),
                active_sessions=1,
                max_in_flight=1,
                duration_ns=100,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    client.release.set()
    clock.advance(100)
    summary = await asyncio.wait_for(task, timeout=1)

    assert len(client.records) == 1
    assert not any(
        isinstance(event.payload, SessionReady) and event.payload.turn_id == "session-unit-0-turn-1"
        for event in events
    )
    assert [
        event.payload.error_code for event in events if isinstance(event.payload, SessionFailed)
    ] == ["duration_exhausted"]
    assert summary.total == summary.succeeded == 1
    assert summary.sessions_failed == 1


@pytest.mark.asyncio
async def test_fixed_active_session_retry_uses_think_time_and_readiness_facts() -> None:
    clock = AdvancingClock()
    client = FailOnceSessionOutputClient()
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=1),
            _recording_fixed_active_sessions_policy(
                active_sessions=1,
                think_time=FixedThinkTime(seconds=1),
                retry=_request_retry("forced_failure"),
            ),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    assert clock.now == 0
    assert client.records[0].request_id == client.records[1].request_id
    assert client.records[0].attempt_id != client.records[1].attempt_id
    assert [
        type(event.payload)
        for event in events
        if isinstance(event.payload, (RequestFailed, RequestRetried, RequestCompleted))
    ] == [RequestFailed, RequestRetried, RequestCompleted]
    assert summary.total == summary.succeeded == 1
    assert summary.attempts == 2


@pytest.mark.asyncio
async def test_fixed_active_session_exhausts_retry_as_one_logical_request() -> None:
    client = AlwaysFailSessionOutputClient()
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=1),
            _recording_fixed_active_sessions_policy(
                active_sessions=1,
                retry=_request_retry("forced_failure"),
            ),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    request_facts = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestFailed, RequestRetried))
    ]
    assert [type(payload) for payload in request_facts] == [
        RequestFailed,
        RequestRetried,
        RequestFailed,
    ]
    assert [
        payload.logical_terminal for payload in request_facts if isinstance(payload, RequestFailed)
    ] == [False, True]
    assert client.records[0].request_id == client.records[1].request_id
    assert client.records[0].attempt_id != client.records[1].attempt_id
    assert summary.total == summary.failed == 1
    assert summary.attempts == 2
    assert summary.sessions_failed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "expected_turns", "terminal_type"),
    [
        (SessionErrorAction.SKIP_TURN, 2, SessionCompleted),
        (SessionErrorAction.END_SESSION, 1, SessionFailed),
    ],
)
async def test_fixed_active_session_error_actions_publish_one_terminal_session_fact(
    action, expected_turns, terminal_type
) -> None:
    client = AlwaysFailSessionOutputClient()
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(30)).__next__,
        clock=AdvancingClock(),
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(1, turns=2),
            _recording_fixed_active_sessions_policy(
                active_sessions=1,
                error_policy=SessionErrorPolicy(action),
            ),
            active_sessions=1,
            max_in_flight=1,
        )
    )

    session_terminals = [
        event.payload
        for event in events
        if isinstance(event.payload, (SessionCompleted, SessionFailed))
    ]
    request_terminals = [
        event.payload
        for event in events
        if isinstance(event.payload, RequestFailed) and event.payload.logical_terminal
    ]
    assert len(client.records) == expected_turns
    assert len(request_terminals) == expected_turns
    assert len(session_terminals) == 1
    assert isinstance(session_terminals[0], terminal_type)
    assert summary.total == summary.failed == expected_turns


@pytest.mark.asyncio
async def test_fixed_active_session_abort_publishes_request_and_session_before_failing_trial() -> (
    None
):
    events = []
    client = AlwaysFailSessionOutputClient()

    with pytest.raises(RuntimeError, match="error policy aborted Trial"):
        await LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(40)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(2, turns=2),
                _recording_fixed_active_sessions_policy(
                    active_sessions=2,
                    error_policy=SessionErrorPolicy(SessionErrorAction.ABORT_TRIAL),
                ),
                active_sessions=2,
                max_in_flight=2,
            )
        )

    request_terminals = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestFailed, RequestCancelled))
        and event.payload.logical_terminal
    ]
    session_terminals = [
        event.payload for event in events if isinstance(event.payload, SessionFailed)
    ]
    assert len(client.records) == 2
    assert {payload.request_id for payload in request_terminals} == {
        spec.request_id for spec in client.records
    }
    assert len(session_terminals) == 2


@pytest.mark.asyncio
async def test_duration_boundary_prevents_session_retry_attempt() -> None:
    clock = ManualClock()
    client = FailingBlockingClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=1),
                _recording_fixed_active_sessions_policy(
                    active_sessions=1,
                    retry=_request_retry("forced_failure"),
                ),
                active_sessions=1,
                max_in_flight=1,
                duration_ns=100,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    client.release.set()
    clock.advance(100)
    summary = await asyncio.wait_for(task, timeout=1)

    assert len(client.records) == 1
    assert not any(isinstance(event.payload, RequestRetried) for event in events)
    assert [
        event.payload.logical_terminal
        for event in events
        if isinstance(event.payload, RequestFailed)
    ] == [True]
    assert [
        event.payload.error_code for event in events if isinstance(event.payload, SessionFailed)
    ] == ["duration_exhausted"]
    assert summary.attempts == summary.total == summary.failed == 1


@pytest.mark.asyncio
async def test_session_drain_timeout_cancels_attempt_and_terminalizes_session() -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                _recording_fixed_active_sessions_policy(active_sessions=1),
                active_sessions=1,
                max_in_flight=1,
                duration_ns=10,
                drain_timeout_ns=20,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)
    clock.advance(10)
    for _ in range(20):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, TrialDraining) for event in events):
            break
    clock.advance(30)

    with pytest.raises(DrainTimeoutError, match="drain timed out"):
        await asyncio.wait_for(task, timeout=1)

    assert client.cancelled == 1
    assert len([e for e in events if isinstance(e.payload, RequestCancelled)]) == 1
    assert [
        event.payload.error_code for event in events if isinstance(event.payload, SessionFailed)
    ] == ["drain_timeout"]
    assert len([e for e in events if isinstance(e.payload, TrialDrainTimedOut)]) == 1


@pytest.mark.asyncio
async def test_session_boundary_successfully_drains_last_in_flight_attempt() -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=1),
                _recording_fixed_active_sessions_policy(active_sessions=1),
                active_sessions=1,
                max_in_flight=1,
                duration_ns=10,
                drain_timeout_ns=20,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)
    clock.advance(10)
    for _ in range(20):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, TrialDraining) for event in events):
            break
    client.release.set()

    summary = await asyncio.wait_for(task, timeout=1)

    assert client.cancelled == 0
    assert len([e for e in events if isinstance(e.payload, RequestCompleted)]) == 1
    assert len([e for e in events if isinstance(e.payload, SessionCompleted)]) == 1
    assert summary.total == summary.succeeded == 1
    assert summary.sessions_completed == 1


@pytest.mark.asyncio
async def test_external_session_trial_cancellation_has_one_request_and_session_terminal() -> None:
    client = BlockingClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                _recording_fixed_active_sessions_policy(active_sessions=1),
                active_sessions=1,
                max_in_flight=1,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert client.cancelled == 1
    assert len([e for e in events if isinstance(e.payload, RequestCancelled)]) == 1
    assert [
        event.payload.error_code for event in events if isinstance(event.payload, SessionFailed)
    ] == ["trial_cancelled"]


@pytest.mark.asyncio
async def test_external_cancellation_reaches_all_session_attempts_before_cleanup_waits() -> None:
    client = CoordinatedCancellationClient(expected=2)
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(30)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(2, turns=1),
                _recording_fixed_active_sessions_policy(active_sessions=2),
                active_sessions=2,
                max_in_flight=2,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)
    task.cancel()
    cancelled_together = True
    try:
        await asyncio.wait_for(client.all_cancelled.wait(), timeout=0.05)
    except asyncio.TimeoutError:
        cancelled_together = False
    finally:
        client.release_cleanup.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert cancelled_together
    assert {spec.request_id for spec in client.records} == set(client.cancelled_request_ids)


@pytest.mark.asyncio
async def test_session_cleanup_sink_failure_preserves_abort_and_releases_sessions() -> None:
    events = []
    failed_once = False

    def sink(event) -> None:
        nonlocal failed_once
        events.append(event)
        payload = event.payload
        if (
            not failed_once
            and isinstance(payload, RequestFailed)
            and payload.result.spec.source_request_id == "session-unit-1-request-0"
        ):
            failed_once = True
            raise RuntimeError("cleanup sink failed")

    with pytest.raises(RuntimeError, match="error policy aborted Trial") as captured:
        await LoadEngine(
            AlwaysFailSessionOutputClient(),
            EventPublisher(sink, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(40)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(2, turns=1),
                _recording_fixed_active_sessions_policy(
                    active_sessions=2,
                    error_policy=SessionErrorPolicy(SessionErrorAction.ABORT_TRIAL),
                ),
                active_sessions=2,
                max_in_flight=2,
            )
        )

    assert failed_once
    assert len([e for e in events if isinstance(e.payload, RequestFailed)]) == 2
    assert len([e for e in events if isinstance(e.payload, SessionFailed)]) == 2
    assert any("cleanup" in note for note in getattr(captured.value, "__notes__", ()))


@pytest.mark.asyncio
async def test_dynamic_context_overflow_is_not_retained_or_dispatched() -> None:
    client = LargeOutputSessionClient()

    with pytest.raises(MemoryError) as captured:
        await LoadEngine(
            client,
            EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                _recording_fixed_active_sessions_policy(
                    active_sessions=1,
                    context=AppendActualOutputPolicy(max_bytes=10_000),
                ),
                active_sessions=1,
                max_in_flight=1,
            )
        )

    message = str(captured.value)
    assert "session_id='id-0'" in message
    assert "unit_id='session-unit-0'" in message
    assert "observed_mb=" in message
    assert "configured_mb=0.001176834" in message
    assert "sensitive-output" not in message
    assert len(client.records) == 1


@pytest.mark.asyncio
async def test_think_timer_exactly_at_duration_boundary_does_not_dispatch() -> None:
    clock = ManualClock()
    client = SessionOutputClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=2),
                _recording_fixed_active_sessions_policy(
                    active_sessions=1,
                    think_time=FixedThinkTime(seconds=0.0000001),
                ),
                active_sessions=1,
                max_in_flight=1,
                duration_ns=100,
            )
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, SessionThinking) for event in events):
            break
    clock.advance(100)

    summary = await asyncio.wait_for(task, timeout=1)

    assert len(client.records) == 1
    assert not any(
        isinstance(event.payload, SessionReady) and event.payload.turn_id == "session-unit-0-turn-1"
        for event in events
    )
    assert summary.sessions_failed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fail_second", "completion_type", "terminal_type"),
    [
        (False, RequestCompleted, SessionCompleted),
        (True, RequestFailed, SessionFailed),
    ],
)
async def test_fixed_active_sessions_complete_before_same_tick_timer_and_input(
    fail_second, completion_type, terminal_type
) -> None:
    class SelectiveThinkTime:
        def delay_ns(self, current, _next_turn, _result) -> int:
            return 100 if current.turn_id == "session-unit-0-turn-0" else 0

    clock = ManualClock()
    client = FirstImmediateSecondControlledClient(fail_second=fail_second)
    events = []
    policy = _recording_fixed_active_sessions_policy(
        active_sessions=2, think_time=SelectiveThinkTime()
    )
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(3, turns=2),
                policy,
                active_sessions=2,
                max_in_flight=2,
            )
        )
    )
    await asyncio.wait_for(client.second_started.wait(), timeout=1)
    for _ in range(20):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, SessionThinking) for event in events):
            break
    client.complete_second()
    clock.advance(100)
    summary = await asyncio.wait_for(task, timeout=1)

    ordered = [event.payload for event in events]
    completion_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, completion_type)
        and payload.result.spec.source_request_id == "session-unit-1-request-0"
    )
    timer_ready_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, SessionReady) and payload.turn_id == "session-unit-0-turn-1"
    )
    replacement_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, SessionStarted) and payload.source_unit_id == "session-unit-2"
    )
    first_terminal_index = next(
        index for index, payload in enumerate(ordered) if isinstance(payload, terminal_type)
    )
    assert completion_index < timer_ready_index
    assert first_terminal_index < replacement_index
    assert summary.sessions_completed + summary.sessions_failed == 3
    assert summary.sessions_failed == int(fail_second)
    assert summary.max_active_sessions == summary.max_in_flight == 2


@pytest.mark.asyncio
async def test_fixed_active_session_high_water_is_independent_of_workload_size() -> None:
    async def run(session_count: int) -> TrialSummary:
        return await LoadEngine(
            ImmediateClient(),
            EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(1_000)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(session_count, turns=2),
                _recording_fixed_active_sessions_policy(active_sessions=2),
                active_sessions=2,
                max_in_flight=2,
            )
        )

    small = await run(3)
    large = await run(30)

    assert small.max_buffered_units == large.max_buffered_units == 3
    assert small.max_buffered_mb == large.max_buffered_mb == pytest.approx(300 / (1024 * 1024))
    assert small.max_active_sessions == large.max_active_sessions == 2
    assert small.max_in_flight == large.max_in_flight == 2


@pytest.mark.asyncio
async def test_deferred_state_bound_is_independent_of_workload_size() -> None:
    class AlwaysDefer:
        def decide(self, snapshot):
            return DeferRequestDecision(snapshot.request_id, 1_000, "not-ready")

    async def run(feed) -> tuple[TrialSummary, list[tuple[int, int]]]:
        summary = await LoadEngine(
            ImmediateClient(),
            EventPublisher(lambda _event: None, monotonic_ns=lambda: 0),
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_concurrency_trial(
                feed,
                _recording_fixed_concurrency_policy(concurrency=3, admission=AlwaysDefer()),
                concurrency=3,
                duration_ns=100,
            )
        )
        return summary, feed.fetches

    small_units, small_unit_fetches = await run(RecordingFeed(3))
    large_units, large_unit_fetches = await run(RecordingFeed(300))
    small_bytes, small_byte_fetches = await run(ByteBoundFeed(3, unit_bytes=700))
    large_bytes, large_byte_fetches = await run(ByteBoundFeed(300, unit_bytes=700))

    assert small_units.expired == large_units.expired == 3
    assert small_unit_fetches == large_unit_fetches == [(3, 1234)]
    assert small_units.max_timer_references == large_units.max_timer_references == 3
    assert small_bytes.expired == large_bytes.expired == 1
    assert small_byte_fetches == large_byte_fetches == [(3, 1234), (2, 534)]
    assert small_bytes.max_timer_references == large_bytes.max_timer_references == 1
    assert all(
        summary.remaining_timer_references == summary.remaining_attempt_tasks == 0
        for summary in (small_units, large_units, small_bytes, large_bytes)
    )


@pytest.mark.asyncio
async def test_session_timer_task_and_context_high_water_is_independent_of_workload_size() -> None:
    async def run(session_count: int) -> TrialSummary:
        clock = AdvancingClock()
        return await LoadEngine(
            SessionOutputClient(),
            EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(1_000)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(session_count, turns=2),
                _recording_fixed_active_sessions_policy(
                    active_sessions=2,
                    think_time=FixedThinkTime(seconds=0.001),
                    context=AppendActualOutputPolicy(max_bytes=1234),
                ),
                active_sessions=2,
                max_in_flight=2,
            )
        )

    small = await run(3)
    large = await run(30)

    assert (small.total, large.total) == (6, 60)
    assert (small.attempts, large.attempts) == (6, 60)
    assert (small.sessions_started, large.sessions_started) == (3, 30)
    assert small.max_buffered_units == large.max_buffered_units == 3
    assert small.max_buffered_mb == large.max_buffered_mb == pytest.approx(300 / (1024 * 1024))
    assert small.max_active_sessions == large.max_active_sessions == 2
    assert small.max_in_flight == large.max_in_flight == 2
    assert small.max_attempt_tasks == large.max_attempt_tasks == 2
    assert small.max_timer_references == large.max_timer_references == 2
    assert 0 < small.max_session_references <= 7
    assert 0 < large.max_session_references <= 7
    assert 0 < small.max_context_mb <= 200 / (1024 * 1024)
    assert 0 < large.max_context_mb <= 200 / (1024 * 1024)
    assert all(
        summary.remaining_attempt_tasks
        == summary.remaining_timer_references
        == summary.remaining_session_references
        == 0
        for summary in (small, large)
    )


@pytest.mark.asyncio
async def test_historical_replay_scales_one_absolute_schedule_from_first_record() -> None:
    clock = AdvancingClock()
    client = RateTrackingClient(clock)
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            HistoricalFeed([100, 104, 110]),
            _recording_historical_policy(time_scale=2),
            concurrency=10,
        )
    )

    due_offsets = [0, 2_000_000_000, 5_000_000_000]
    assert client.dispatch_times == due_offsets
    assert [record.source_request_id for record in client.records] == [
        "source-0",
        "source-1",
        "source-2",
    ]
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(offset, 0) for offset in due_offsets
    ]
    assert not any(isinstance(event.payload, PermitCreated) for event in events)
    _assert_summary_with_buffer_high_water(summary, TrialSummary(3, 3, 0, 3, 3, 0, 0, 1, 0, 0), 3)


@pytest.mark.asyncio
async def test_historical_replay_lag_does_not_drift_later_due_times() -> None:
    clock = LaggingClock(lag_ns=7)
    client = RateTrackingClient(clock)
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            HistoricalFeed([100, 101, 102]),
            _recording_historical_policy(time_scale=1),
            concurrency=3,
        )
    )

    assert client.dispatch_times == [0, 1_000_000_007, 2_000_000_007]
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(0, 0),
        ClientLagSampled(1_000_000_000, 7),
        ClientLagSampled(2_000_000_000, 7),
    ]
    assert summary.max_dispatch_lag_ns == 7


@pytest.mark.asyncio
async def test_historical_replay_lag_observes_admission_delay_and_rejection() -> None:
    clock = AdvancingClock()

    class DelayedReject:
        def decide(self, snapshot):
            clock.now += 7
            return RejectRequestDecision(snapshot.request_id, "policy-rejected")

    events = []

    def delayed_sink(event) -> None:
        events.append(event)
        if isinstance(event.payload, RequestAdmissionTerminated):
            clock.now += 5

    summary = await LoadEngine(
        ImmediateClient(),
        EventPublisher(delayed_sink, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            HistoricalFeed([100]),
            _recording_historical_policy(time_scale=1, admission=DelayedReject()),
            concurrency=1,
        )
    )

    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(0, 12)
    ]
    assert summary.rejected == summary.total == 1
    assert summary.admitted == summary.attempts == 0
    assert summary.max_dispatch_lag_ns == 12


@pytest.mark.asyncio
async def test_historical_replay_preserves_prepared_order_for_equal_times() -> None:
    clock = AdvancingClock()
    client = RateTrackingClient(clock)
    events = []
    await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            HistoricalFeed([100, 100, 100.000001]),
            _recording_historical_policy(time_scale=1),
            concurrency=3,
        )
    )

    assert client.dispatch_times == [0, 0, 1_000]
    assert [
        event.payload.source_request_id
        for event in events
        if isinstance(event.payload, RequestScheduled)
    ] == ["source-0", "source-1", "source-2"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("timestamps", "message"),
    [
        ([None], "no timestamp"),
        (["not-a-datetime"], "invalid created time"),
        ([100, 102, 101], "not time ordered"),
    ],
)
async def test_historical_replay_rejects_invalid_history_before_dispatching_it(
    timestamps, message
) -> None:
    events = []
    client = ImmediateClient()

    with pytest.raises(ValueError, match=message):
        await LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=AdvancingClock(),
        ).run_trial(
            _fixed_concurrency_trial(
                HistoricalFeed(timestamps),
                _recording_historical_policy(time_scale=1),
                concurrency=3,
            )
        )

    invalid_source = f"source-{len(timestamps) - 1}"
    assert not any(
        isinstance(event.payload, RequestScheduled)
        and event.payload.source_request_id == invalid_source
        for event in events
    )


@pytest.mark.asyncio
async def test_historical_replay_duration_closes_before_later_due_request() -> None:
    clock = AdvancingClock()
    client = RateTrackingClient(clock)
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            HistoricalFeed([100, 101, 102]),
            _recording_historical_policy(time_scale=1),
            concurrency=3,
            duration_ns=1_500_000_000,
        )
    )

    assert client.dispatch_times == [0, 1_000_000_000]
    assert any(isinstance(event.payload, TrialDraining) for event in events)
    assert summary.total == summary.admitted == summary.attempts == 2
    assert summary.max_timer_references == 1
    assert summary.remaining_timer_references == 0


@pytest.mark.asyncio
async def test_historical_replay_completion_precedes_same_tick_due_request() -> None:
    clock = ManualClock()
    client = FirstControlledThenImmediateClient()
    events = []
    policy = _recording_historical_policy(time_scale=1)
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                HistoricalFeed([100, 100.1]),
                policy,
                concurrency=1,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.now = 100_000_000
    client.complete_first()
    for _ in range(20):
        await asyncio.sleep(0)
        if len(client.records) == 2:
            break
    summary = await asyncio.wait_for(task, timeout=1)

    ordered = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCompleted, RequestScheduled))
    ]
    completion_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestCompleted)
        and payload.result.spec.source_request_id == "source-0"
    )
    second_schedule_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestScheduled) and payload.source_request_id == "source-1"
    )
    assert completion_index < second_schedule_index
    assert [snapshot.cause for snapshot in policy.snapshots] == [
        SnapshotCause.INDEPENDENT_ADMISSION,
        SnapshotCause.ATTEMPT_COMPLETION,
        SnapshotCause.INDEPENDENT_ADMISSION,
        SnapshotCause.ATTEMPT_COMPLETION,
    ]
    assert summary.total == summary.admitted == summary.attempts == 2


@pytest.mark.asyncio
async def test_session_candidate_due_scales_absolute_schedule_without_permits() -> None:
    epoch = datetime(2024, 1, 1, tzinfo=timezone.utc)
    clock = AdvancingClock()
    client = RateTrackingClient(clock)
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(40)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(
                session_count=2,
                turns=1,
                historical_starts=(epoch, epoch + timedelta(seconds=1)),
            ),
            _recording_session_historical_policy(time_scale=2, active_sessions=2),
            active_sessions=2,
            max_in_flight=2,
        )
    )

    assert client.dispatch_times == [0, 500_000_000]
    assert summary.sessions_started == summary.sessions_completed == 2
    assert not any(isinstance(event.payload, PermitCreated) for event in events)
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(0, 0),
        ClientLagSampled(500_000_000, 0),
    ]


@pytest.mark.asyncio
async def test_session_candidate_due_lag_does_not_drift_later_due_times() -> None:
    epoch = datetime(2024, 1, 1, tzinfo=timezone.utc)
    clock = LaggingClock(lag_ns=7)
    client = RateTrackingClient(clock)
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(40)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(
                session_count=2,
                turns=1,
                historical_starts=(epoch, epoch + timedelta(seconds=1)),
            ),
            _recording_session_historical_policy(time_scale=1, active_sessions=2),
            active_sessions=2,
            max_in_flight=2,
        )
    )

    assert client.dispatch_times == [0, 1_000_000_007]
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(0, 0),
        ClientLagSampled(1_000_000_000, 7),
    ]
    assert summary.max_dispatch_lag_ns == 7


@pytest.mark.asyncio
async def test_session_candidate_due_duration_closes_before_later_session() -> None:
    epoch = datetime(2024, 1, 1, tzinfo=timezone.utc)
    clock = AdvancingClock()
    client = RateTrackingClient(clock)
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(40)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_active_sessions_trial(
            TrialSessionFeed(
                session_count=3,
                turns=1,
                historical_starts=(
                    epoch,
                    epoch + timedelta(seconds=1),
                    epoch + timedelta(seconds=2),
                ),
            ),
            _recording_session_historical_policy(time_scale=1, active_sessions=3),
            active_sessions=3,
            max_in_flight=3,
            duration_ns=1_500_000_000,
        )
    )

    assert client.dispatch_times == [0, 1_000_000_000]
    assert any(isinstance(event.payload, TrialDraining) for event in events)
    assert summary.sessions_started == summary.sessions_completed == 2
    assert summary.remaining_timer_references == 0


@pytest.mark.asyncio
async def test_session_candidate_due_completion_precedes_same_tick_due_session() -> None:
    epoch = datetime(2024, 1, 1, tzinfo=timezone.utc)
    clock = ManualClock()
    client = FirstControlledThenImmediateClient()
    events = []
    policy = _recording_session_historical_policy(time_scale=1, active_sessions=1)
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(40)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(
                    session_count=2,
                    turns=1,
                    historical_starts=(epoch, epoch + timedelta(milliseconds=100)),
                ),
                policy,
                active_sessions=1,
                max_in_flight=1,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.now = 100_000_000
    client.complete_first()
    for _ in range(40):
        await asyncio.sleep(0)
        if len(client.records) == 2:
            break
    summary = await asyncio.wait_for(task, timeout=1)

    ordered = [
        event.payload
        for event in events
        if isinstance(event.payload, (SessionCompleted, SessionStarted, RequestCompleted))
    ]
    first_completion = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, (SessionCompleted, RequestCompleted))
    )
    second_start = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, SessionStarted) and index > 0
    )
    assert first_completion < second_start
    assert summary.sessions_started == summary.sessions_completed == 2


@pytest.mark.asyncio
async def test_request_rate_uses_one_global_absolute_permit_stream() -> None:
    clock = AdvancingClock()
    client = RateTrackingClient(clock)
    events = []
    policy = _recording_request_rate_policy(request_rate=2)
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    )

    summary = await engine.run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(4),
            policy,
            concurrency=10,
            duration_ns=1_600_000_000,
        )
    )

    due_offsets = [0, 500_000_000, 1_000_000_000, 1_500_000_000]
    assert client.dispatch_times == due_offsets
    assert [event.payload for event in events if isinstance(event.payload, PermitCreated)] == [
        PermitCreated(offset) for offset in due_offsets
    ]
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(offset, 0) for offset in due_offsets
    ]
    assert not any(isinstance(event.payload, PermitUnmet) for event in events)
    _assert_summary_with_buffer_high_water(summary, TrialSummary(4, 4, 0, 4, 4, 0, 0, 1, 0, 0), 3)


@pytest.mark.asyncio
async def test_request_rate_does_not_create_permit_at_duration_boundary() -> None:
    clock = AdvancingClock()
    client = RateTrackingClient(clock)
    events = []

    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(3),
            _recording_request_rate_policy(request_rate=2),
            concurrency=3,
            duration_ns=1_000_000_000,
        )
    )

    assert client.dispatch_times == [0, 500_000_000]
    assert [event.payload for event in events if isinstance(event.payload, PermitCreated)] == [
        PermitCreated(0),
        PermitCreated(500_000_000),
    ]
    assert summary.attempts == summary.admitted == summary.total == 2


@pytest.mark.asyncio
async def test_request_rate_boundary_terminalizes_every_overdue_permit() -> None:
    clock = ManualClock()
    client = ImmediateClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(10),
                _recording_request_rate_policy(request_rate=10),
                concurrency=10,
                duration_ns=310_000_000,
            )
        )
    )
    for _ in range(10):
        await asyncio.sleep(0)
        if client.records:
            break

    clock.advance(310_000_000)
    summary = await asyncio.wait_for(task, timeout=1)

    assert len(client.records) == 1
    assert [event.payload for event in events if isinstance(event.payload, PermitCreated)] == [
        PermitCreated(offset) for offset in (0, 100_000_000, 200_000_000, 300_000_000)
    ]
    assert [event.payload for event in events if isinstance(event.payload, PermitUnmet)] == [
        PermitUnmet(offset, "trial_boundary") for offset in (100_000_000, 200_000_000, 300_000_000)
    ]
    assert summary.unmet_permits == 3


@pytest.mark.asyncio
async def test_request_rate_capacity_pressure_expires_permits_without_debt() -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    )
    task = asyncio.create_task(
        engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(10),
                _recording_request_rate_policy(request_rate=10),
                concurrency=1,
                duration_ns=310_000_000,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    for due_ns in (100_000_000, 200_000_000, 300_000_000):
        clock.advance(due_ns)
        for _ in range(10):
            await asyncio.sleep(0)
            unmet = [event for event in events if isinstance(event.payload, PermitUnmet)]
            if len(unmet) == due_ns // 100_000_000:
                break

    client.release.set()
    for _ in range(10):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, RequestCompleted) for event in events):
            break
    clock.advance(310_000_000)
    summary = await asyncio.wait_for(task, timeout=1)

    assert len(client.records) == 1
    assert summary.unmet_permits == 3
    assert summary.attempts == summary.admitted == summary.total == 1
    assert [event.payload for event in events if isinstance(event.payload, PermitCreated)] == [
        PermitCreated(offset) for offset in (0, 100_000_000, 200_000_000, 300_000_000)
    ]
    assert [event.payload for event in events if isinstance(event.payload, PermitUnmet)] == [
        PermitUnmet(offset, "max_in_flight") for offset in (100_000_000, 200_000_000, 300_000_000)
    ]


@pytest.mark.asyncio
async def test_request_rate_all_permits_unmet_when_candidate_bound_is_deferred() -> None:
    class AlwaysDefer:
        def decide(self, snapshot):
            return DeferRequestDecision(snapshot.request_id, 1_000_000_000, "not-ready")

    clock = ManualClock()
    client = ImmediateClient()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_request_rate_policy(request_rate=10, admission=AlwaysDefer()),
                concurrency=1,
                duration_ns=310_000_000,
            )
        )
    )
    for _ in range(10):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, PermitCreated) for event in events):
            break

    for due_ns in (100_000_000, 200_000_000, 300_000_000):
        clock.advance(due_ns)
        for _ in range(10):
            await asyncio.sleep(0)
            permit_count = len(
                [event for event in events if isinstance(event.payload, PermitCreated)]
            )
            if permit_count == due_ns // 100_000_000 + 1:
                break
    clock.advance(310_000_000)
    summary = await asyncio.wait_for(task, timeout=1)

    assert client.records == []
    assert summary.unmet_permits == 4
    assert summary.expired == 1
    assert [event.payload for event in events if isinstance(event.payload, PermitUnmet)] == [
        PermitUnmet(0, "admission_deferred"),
        PermitUnmet(100_000_000, "candidate_bound"),
        PermitUnmet(200_000_000, "candidate_bound"),
        PermitUnmet(300_000_000, "candidate_bound"),
    ]


@pytest.mark.asyncio
async def test_request_rate_stops_after_source_exhaustion_without_duration() -> None:
    clock = ManualClock()
    events = []
    task = asyncio.create_task(
        LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(2),
                _recording_request_rate_policy(request_rate=10),
                concurrency=2,
            )
        )
    )
    for _ in range(10):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, PermitCreated) for event in events):
            break
    clock.advance(100_000_000)
    for _ in range(10):
        await asyncio.sleep(0)
        completed = [event for event in events if isinstance(event.payload, RequestCompleted)]
        if len(completed) == 2:
            break
    clock.advance(200_000_000)
    summary = await asyncio.wait_for(task, timeout=1)

    assert summary.total == summary.admitted == summary.attempts == 2
    assert summary.unmet_permits == 1
    assert [event.payload for event in events if isinstance(event.payload, PermitCreated)] == [
        PermitCreated(offset) for offset in (0, 100_000_000, 200_000_000)
    ]
    assert [event.payload for event in events if isinstance(event.payload, PermitUnmet)] == [
        PermitUnmet(200_000_000, "source_exhausted")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arrival",
    [ArrivalKind.DETERMINISTIC, ArrivalKind.POISSON, ArrivalKind.GAMMA],
)
async def test_request_rate_seed_reproduces_due_and_dispatch_sequences(arrival) -> None:
    async def run_once():
        clock = AdvancingClock()
        events = []
        policy = _recording_request_rate_policy(
            request_rate=4,
            arrival=arrival,
            burstiness=0.5,
            global_seed=19,
        )
        await LoadEngine(
            RateTrackingClient(clock),
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(100)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(20),
                policy,
                concurrency=10,
                duration_ns=1_000_000_000,
            )
        )
        return (
            [
                event.payload.due_offset_ns
                for event in events
                if isinstance(event.payload, PermitCreated)
            ],
            [
                event.payload.source_request_id
                for event in events
                if isinstance(event.payload, RequestScheduled)
            ],
            policy.snapshots,
        )

    first = await run_once()
    second = await run_once()

    assert first == second
    assert first[0] == sorted(first[0])
    assert first[0]


@pytest.mark.asyncio
async def test_request_rate_dispatch_lag_uses_absolute_permit_due_time() -> None:
    clock = LaggingClock(lag_ns=7)
    client = RateTrackingClient(clock)
    events = []
    summary = await LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(3),
            _recording_request_rate_policy(request_rate=10),
            concurrency=3,
            duration_ns=250_000_000,
        )
    )

    assert client.dispatch_times == [0, 100_000_007, 200_000_007]
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(0, 0),
        ClientLagSampled(100_000_000, 7),
        ClientLagSampled(200_000_000, 7),
    ]
    assert summary.max_dispatch_lag_ns == 7


@pytest.mark.asyncio
async def test_request_rate_completion_precedes_same_tick_permit() -> None:
    clock = ManualClock()
    client = FirstControlledThenImmediateClient()
    events = []
    policy = _recording_request_rate_policy(request_rate=10)
    task = asyncio.create_task(
        LoadEngine(
            client,
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(f"id-{index}" for index in range(20)).__next__,
            clock=clock,
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(2),
                policy,
                concurrency=1,
                duration_ns=150_000_000,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.now = 100_000_000
    client.complete_first()
    for _ in range(20):
        await asyncio.sleep(0)
        if len(client.records) == 2:
            break
    clock.advance(150_000_000)
    summary = await asyncio.wait_for(task, timeout=1)

    ordered = [
        event.payload
        for event in events
        if isinstance(
            event.payload,
            (RequestCompleted, PermitCreated, RequestScheduled),
        )
    ]
    completion_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestCompleted)
        and payload.result.spec.source_request_id == "source-0"
    )
    permit_index = ordered.index(PermitCreated(100_000_000))
    second_schedule_index = next(
        index
        for index, payload in enumerate(ordered)
        if isinstance(payload, RequestScheduled) and payload.source_request_id == "source-1"
    )
    assert completion_index < permit_index < second_schedule_index
    assert [snapshot.cause for snapshot in policy.snapshots] == [
        SnapshotCause.INDEPENDENT_ADMISSION,
        SnapshotCause.ATTEMPT_COMPLETION,
        SnapshotCause.INDEPENDENT_ADMISSION,
        SnapshotCause.ATTEMPT_COMPLETION,
    ]
    assert summary.total == summary.admitted == summary.attempts == 2


@pytest.mark.asyncio
async def test_fixed_concurrency_orders_same_tick_completions_deterministically() -> None:
    clock = ManualClock()
    events = []
    policy = _recording_fixed_concurrency_policy(concurrency=2)

    summary = await LoadEngine(
        CoordinatedCompletionClient(expected=2),
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(2),
            policy,
            concurrency=2,
        )
    )

    assert [
        event.payload.result.spec.source_request_id
        for event in events
        if isinstance(event.payload, RequestCompleted)
    ] == ["source-1", "source-0"]
    completion_snapshots = [
        snapshot
        for snapshot in policy.snapshots
        if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION
    ]
    assert {snapshot.now_ns for snapshot in completion_snapshots} == {0}
    assert [snapshot.completion.candidate.candidate_id for snapshot in completion_snapshots] == [
        "unit-1",
        "unit-0",
    ]
    assert summary.total == summary.succeeded == summary.attempts == 2


@pytest.mark.asyncio
async def test_fixed_concurrency_runs_through_trial_seam_with_ordered_facts() -> None:
    feed = RecordingFeed(3)
    policy = _recording_fixed_concurrency_policy()
    client = ReverseFirstPairClient()
    clock = OrderedClock()
    events = []
    request_ids = iter(f"request-id-{index}" for index in range(20))
    publisher = EventPublisher(
        events.append,
        id_factory=lambda: f"event-{len(events)}",
        monotonic_ns=lambda: 0,
    )
    engine = LoadEngine(client, publisher, id_factory=lambda: next(request_ids), clock=clock)

    summary = await engine.run_trial(_fixed_concurrency_trial(feed, policy))

    _assert_summary_with_buffer_high_water(
        summary,
        TrialSummary(
            total=3,
            succeeded=3,
            failed=0,
            attempts=3,
            admitted=3,
            rejected=0,
            expired=0,
            max_in_flight=2,
        ),
        3,
    )
    assert client.completion_order[:2] == ["source-1", "source-0"]
    assert [
        event.payload.result.spec.source_request_id
        for event in events
        if isinstance(event.payload, RequestCompleted)
    ] == ["source-0", "source-1", "source-2"]

    assert len({record.request_id for record in client.records}) == 3
    assert len({record.attempt_id for record in client.records}) == 3
    assert all(record.request_id != record.attempt_id for record in client.records)
    assert [
        event.payload.request_id for event in events if isinstance(event.payload, RequestScheduled)
    ] == [record.request_id for record in client.records]
    assert feed.fetches == [(3, 1234)]
    assert len(feed.starvation_ns) == 1
    assert feed.starvation_ns[0] > 0

    request_events = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestScheduled, RequestStarted, RequestCompleted))
    ]
    assert [type(event) for event in request_events].count(RequestScheduled) == 3
    assert [type(event) for event in request_events].count(RequestStarted) == 3
    assert [type(event) for event in request_events].count(RequestCompleted) == 3
    snapshot_ticks = [snapshot.now_ns for snapshot in policy.snapshots]
    assert snapshot_ticks == sorted(set(snapshot_ticks))
    assert clock.reads >= len(snapshot_ticks)
    assert all(
        {field.name for field in fields(snapshot)}.isdisjoint(
            {"prompt", "response", "feed", "task", "payload"}
        )
        for snapshot in policy.snapshots
    )
    assert [snapshot.cause for snapshot in policy.snapshots[:5]] == [
        SnapshotCause.INDEPENDENT_ADMISSION,
        SnapshotCause.INDEPENDENT_ADMISSION,
        SnapshotCause.ATTEMPT_COMPLETION,
        SnapshotCause.ATTEMPT_COMPLETION,
        SnapshotCause.INDEPENDENT_ADMISSION,
    ]
    assert [snapshot.completion.candidate.candidate_id for snapshot in policy.snapshots[2:4]] == [
        "unit-0",
        "unit-1",
    ]


@pytest.mark.asyncio
async def test_fixed_concurrency_rejection_terminates_without_an_attempt() -> None:
    class RejectAll:
        def decide(self, snapshot):
            return RejectRequestDecision(snapshot.request_id, "private-policy-detail")

    feed = RecordingFeed(1)
    policy = _recording_fixed_concurrency_policy(concurrency=1, admission=RejectAll())
    client = ReverseFirstPairClient()
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-unused"]).__next__,
        clock=OrderedClock(),
    )

    summary = await engine.run_trial(_fixed_concurrency_trial(feed, policy, concurrency=1))

    _assert_summary_with_buffer_high_water(summary, TrialSummary(1, 0, 0, 0, 0, 1, 0, 0), 1)
    assert client.records == []
    assert [
        event.payload for event in events if isinstance(event.payload, RequestAdmissionTerminated)
    ] == [
        RequestAdmissionTerminated(
            "logical-1",
            "source-0",
            AdmissionTerminalOutcome.REJECTED,
            "private-policy-detail",
        )
    ]
    assert not any(
        isinstance(event.payload, (RequestScheduled, RequestStarted, RequestCompleted))
        for event in events
    )


@pytest.mark.asyncio
async def test_fixed_concurrency_rejection_preserves_reason() -> None:
    class RejectAll:
        def decide(self, snapshot):
            return RejectRequestDecision(snapshot.request_id, "private-policy-detail")

    events = []
    engine = LoadEngine(
        ImmediateClient(),
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-unused"]).__next__,
        clock=OrderedClock(),
    )

    await engine.run_trial(
        _fixed_concurrency_trial(
            RecordingFeed(1),
            _recording_fixed_concurrency_policy(concurrency=1, admission=RejectAll()),
            concurrency=1,
        )
    )

    terminal = next(
        event.payload for event in events if isinstance(event.payload, RequestAdmissionTerminated)
    )
    assert terminal.reason == "private-policy-detail"


@pytest.mark.asyncio
async def test_fixed_concurrency_defer_reuses_logical_request_identity() -> None:
    class DeferOnce:
        def __init__(self) -> None:
            self.calls = 0

        def decide(self, snapshot):
            self.calls += 1
            if self.calls == 1:
                return DeferRequestDecision(snapshot.request_id, 50, "capacity-guard")
            return AdmitRequestDecision(snapshot.request_id)

    feed = RecordingFeed(1)
    policy = _recording_fixed_concurrency_policy(concurrency=1, admission=DeferOnce())
    client = ImmediateClient()
    clock = AdvancingClock()
    transitions = []
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=clock,
        lifecycle_observer=lambda request_id, _previous, current: transitions.append(
            (request_id, current)
        ),
    )

    summary = await engine.run_trial(_fixed_concurrency_trial(feed, policy, concurrency=1))

    _assert_summary_with_buffer_high_water(summary, TrialSummary(1, 1, 0, 1, 1, 0, 0, 1), 1)
    assert [snapshot.now_ns for snapshot in policy.snapshots[:2]] == [0, 50]
    assert len({snapshot.candidate for snapshot in policy.snapshots[:2]}) == 1
    assert [(item.request_id, item.attempt_id) for item in client.records] == [
        ("logical-1", "attempt-1")
    ]
    assert transitions[:6] == [
        ("logical-1", RequestLifecycleState.READY),
        ("logical-1", RequestLifecycleState.ADMISSION_PENDING),
        ("logical-1", RequestLifecycleState.DEFERRED),
        ("logical-1", RequestLifecycleState.READY),
        ("logical-1", RequestLifecycleState.ADMISSION_PENDING),
        ("logical-1", RequestLifecycleState.ADMITTED),
    ]
    assert len([event for event in events if isinstance(event.payload, RequestScheduled)]) == 1


@pytest.mark.asyncio
async def test_fixed_concurrency_deferred_request_expires_at_duration_boundary() -> None:
    class DeferPastBoundary:
        def decide(self, snapshot):
            return DeferRequestDecision(snapshot.request_id, 1_000, "not-ready")

    feed = RecordingFeed(1)
    policy = _recording_fixed_concurrency_policy(concurrency=1, admission=DeferPastBoundary())
    client = ImmediateClient()
    clock = AdvancingClock()
    transitions = []
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(["logical-1", "attempt-unused"]).__next__,
        clock=clock,
        lifecycle_observer=lambda _request_id, _previous, current: transitions.append(current),
    )

    summary = await engine.run_trial(
        _fixed_concurrency_trial(feed, policy, concurrency=1, duration_ns=100)
    )

    _assert_summary_with_buffer_high_water(summary, TrialSummary(1, 0, 0, 0, 0, 0, 1, 0), 1)
    assert clock.now == 100
    assert client.records == []
    assert transitions[-1] is RequestLifecycleState.EXPIRED
    terminal = next(
        event.payload for event in events if isinstance(event.payload, RequestAdmissionTerminated)
    )
    assert terminal == RequestAdmissionTerminated(
        "logical-1",
        "source-0",
        AdmissionTerminalOutcome.EXPIRED,
        "trial_boundary",
    )


@pytest.mark.asyncio
async def test_unknown_policy_command_publishes_body_free_invariant_failure() -> None:
    class InvalidPolicy(CapacityPolicyStub):
        def decide(self, _snapshot):
            return {"prompt": "TOP-SECRET"}

    events = []
    client = ImmediateClient()
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-unused"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(SchedulerInvariantError, match="unknown-command"):
        await engine.run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), InvalidPolicy(), concurrency=1)
        )

    assert client.records == []
    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure == SchedulerInvariantFailed(
        SchedulerInvariantCode.UNKNOWN_COMMAND,
        candidate_id="unit-0",
        generation=0,
    )
    assert "TOP-SECRET" not in repr(failure)
    assert {field.name for field in fields(failure)} == {
        "code",
        "candidate_id",
        "generation",
    }


@pytest.mark.asyncio
async def test_unknown_command_with_malformed_candidate_uses_typed_invariant() -> None:
    class MalformedCommand:
        candidate = "TOP-SECRET"

    class InvalidPolicy(CapacityPolicyStub):
        def decide(self, _snapshot):
            return MalformedCommand()

    events = []
    engine = LoadEngine(
        ImmediateClient(),
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-unused"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(SchedulerInvariantError, match="unknown-command"):
        await engine.run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), InvalidPolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure == SchedulerInvariantFailed(
        SchedulerInvariantCode.UNKNOWN_COMMAND,
        candidate_id="unit-0",
        generation=0,
    )
    assert "TOP-SECRET" not in repr(failure)


@pytest.mark.asyncio
async def test_duration_drain_timeout_cancels_only_in_flight_attempts() -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=clock,
    )
    trial = _fixed_concurrency_trial(
        RecordingFeed(2),
        _recording_fixed_concurrency_policy(concurrency=1),
        concurrency=1,
        duration_ns=10,
        drain_timeout_ns=20,
    )
    task = asyncio.create_task(engine.run_trial(trial))
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.advance(10)
    for _ in range(10):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, TrialDraining) for event in events):
            break
    clock.advance(30)

    with pytest.raises(DrainTimeoutError, match="drain timed out"):
        await asyncio.wait_for(task, timeout=1)

    assert client.cancelled == 1
    assert len([event for event in events if isinstance(event.payload, RequestScheduled)]) == 1
    assert len([event for event in events if isinstance(event.payload, RequestCancelled)]) == 1
    assert [event.payload for event in events if isinstance(event.payload, TrialDraining)] == [
        TrialDraining(1)
    ]
    assert [event.payload for event in events if isinstance(event.payload, TrialDrainTimedOut)] == [
        TrialDrainTimedOut(1, 20 / 1e9)
    ]


@pytest.mark.asyncio
async def test_duration_boundary_successfully_drains_existing_attempt() -> None:
    clock = ManualClock()
    client = BlockingClient()
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=clock,
    )
    task = asyncio.create_task(
        engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(2),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
                duration_ns=10,
                drain_timeout_ns=20,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    clock.advance(10)
    for _ in range(10):
        await asyncio.sleep(0)
        if any(isinstance(event.payload, TrialDraining) for event in events):
            break
    client.release.set()
    summary = await asyncio.wait_for(task, timeout=1)

    _assert_summary_with_buffer_high_water(summary, TrialSummary(1, 1, 0, 1, 1, 0, 0, 1), 2)
    assert client.cancelled == 0
    assert len([event for event in events if isinstance(event.payload, RequestCompleted)]) == 1
    assert not any(isinstance(event.payload, TrialDrainTimedOut) for event in events)


@pytest.mark.asyncio
async def test_external_cancellation_emits_one_terminal_fact_per_in_flight_request() -> None:
    client = BlockingClient()
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    )
    task = asyncio.create_task(
        engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    terminal = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCancelled, RequestCompleted))
    ]
    assert client.cancelled == 1
    assert len(terminal) == 1
    assert isinstance(terminal[0], RequestCancelled)
    assert terminal[0].request_id == "logical-1"


@pytest.mark.asyncio
async def test_scheduled_event_failure_still_emits_one_logical_terminal_fact() -> None:
    events = []

    def fail_scheduled(event) -> None:
        events.append(event)
        if isinstance(event.payload, RequestScheduled):
            raise RuntimeError("critical sink failed")

    client = ImmediateClient()
    engine = LoadEngine(
        client,
        EventPublisher(fail_scheduled, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(RuntimeError, match="critical sink failed"):
        await engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
            )
        )

    assert client.records == []
    terminal = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCancelled, RequestCompleted))
    ]
    assert len(terminal) == 1
    assert isinstance(terminal[0], RequestCancelled)
    assert terminal[0].request_id == "logical-1"


@pytest.mark.asyncio
async def test_session_scheduled_event_failure_emits_request_and_session_terminals() -> None:
    events = []

    def fail_scheduled(event) -> None:
        events.append(event)
        if isinstance(event.payload, RequestScheduled):
            raise RuntimeError("critical Session sink failed")

    client = ImmediateClient()
    engine = LoadEngine(
        client,
        EventPublisher(fail_scheduled, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=AdvancingClock(),
    )

    with pytest.raises(RuntimeError, match="critical Session sink failed"):
        await engine.run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(1, turns=1),
                _recording_fixed_active_sessions_policy(active_sessions=1),
                active_sessions=1,
                max_in_flight=1,
            )
        )

    assert client.records == []
    terminal = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCancelled, RequestCompleted))
    ]
    assert len(terminal) == 1
    assert isinstance(terminal[0], RequestCancelled)
    assert len([event for event in events if isinstance(event.payload, SessionFailed)]) == 1


@pytest.mark.asyncio
async def test_started_event_failure_still_emits_one_logical_terminal_fact() -> None:
    events = []

    def fail_started(event) -> None:
        events.append(event)
        if isinstance(event.payload, RequestStarted):
            raise RuntimeError("critical start sink failed")

    client = ImmediateClient()
    engine = LoadEngine(
        client,
        EventPublisher(fail_started, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(RuntimeError, match="critical start sink failed"):
        await engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
            )
        )

    assert client.records == []
    terminal = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCancelled, RequestCompleted))
    ]
    assert len(terminal) == 1
    assert isinstance(terminal[0], RequestCancelled)
    assert terminal[0].request_id == "logical-1"


@pytest.mark.asyncio
async def test_response_event_failure_still_emits_one_logical_terminal_fact() -> None:
    events = []

    def fail_first_output(event) -> None:
        events.append(event)
        if isinstance(event.payload, FirstOutputReceived):
            raise RuntimeError("critical response sink failed")

    client = FirstOutputClient()
    engine = LoadEngine(
        client,
        EventPublisher(fail_first_output, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(RuntimeError, match="critical response sink failed"):
        await engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
            )
        )

    terminal = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCancelled, RequestCompleted))
    ]
    assert len(client.records) == 1
    assert len(terminal) == 1
    assert isinstance(terminal[0], RequestCancelled)
    assert terminal[0].request_id == "logical-1"


@pytest.mark.asyncio
async def test_terminal_event_failure_cancels_other_in_flight_attempts() -> None:
    events = []

    def fail_completed(event) -> None:
        events.append(event)
        if isinstance(event.payload, RequestCompleted):
            raise RuntimeError("critical terminal sink failed")

    client = FirstCompletesSecondBlocksClient()
    engine = LoadEngine(
        client,
        EventPublisher(fail_completed, monotonic_ns=lambda: 0),
        id_factory=iter(f"id-{index}" for index in range(10)).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(RuntimeError, match="critical terminal sink failed"):
        await engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(2),
                _recording_fixed_concurrency_policy(concurrency=2),
                concurrency=2,
            )
        )

    terminal = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCancelled, RequestCompleted))
    ]
    assert client.cancelled == 1
    assert len(terminal) == 2
    assert len({event.request_id for event in terminal}) == 2


@pytest.mark.asyncio
async def test_exception_cleanup_preserves_other_completed_independent_fact() -> None:
    events = []
    failed_once = False

    def fail_first_completed(event) -> None:
        nonlocal failed_once
        events.append(event)
        if not failed_once and isinstance(event.payload, RequestCompleted):
            failed_once = True
            raise RuntimeError("critical terminal sink failed")

    client = CoordinatedCompletionClient(expected=2)
    with pytest.raises(RuntimeError, match="critical terminal sink failed"):
        await LoadEngine(
            client,
            EventPublisher(fail_first_completed, monotonic_ns=lambda: 0),
            id_factory=iter(f"id-{index}" for index in range(10)).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(2),
                _recording_fixed_concurrency_policy(concurrency=2),
                concurrency=2,
            )
        )

    completed = [event.payload for event in events if isinstance(event.payload, RequestCompleted)]
    assert len(completed) == 2
    assert {payload.request_id for payload in completed} == {
        spec.request_id for spec in client.records
    }


@pytest.mark.asyncio
async def test_stale_candidate_generation_publishes_typed_invariant() -> None:
    delegate = _recording_fixed_concurrency_policy(concurrency=1)

    class StalePolicy(CapacityPolicyStub):
        def decide(self, snapshot):
            command = delegate.decide(snapshot)
            if snapshot.cause is SnapshotCause.INDEPENDENT_ADMISSION:
                return replace(
                    command,
                    candidate=replace(
                        command.candidate, generation=command.candidate.generation + 1
                    ),
                )
            return command

    events = []
    engine = LoadEngine(
        ImmediateClient(),
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-unused"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(SchedulerInvariantError, match="stale-generation"):
        await engine.run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), StalePolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.STALE_GENERATION
    assert (failure.candidate_id, failure.generation) == ("unit-0", 0)


@pytest.mark.asyncio
async def test_feed_unit_limit_violation_fails_before_admission() -> None:
    events = []
    client = ImmediateClient()
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        clock=OrderedClock(),
    )

    with pytest.raises(SchedulerInvariantError, match="limit-exceeded"):
        await engine.run_trial(
            _fixed_concurrency_trial(
                OverflowFeed(4),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
            )
        )

    assert client.records == []
    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure == SchedulerInvariantFailed(SchedulerInvariantCode.LIMIT_EXCEEDED)


@pytest.mark.asyncio
async def test_ineligible_candidate_identity_publishes_typed_invariant() -> None:
    delegate = _recording_fixed_concurrency_policy(concurrency=1)

    class IneligiblePolicy(CapacityPolicyStub):
        def decide(self, snapshot):
            command = delegate.decide(snapshot)
            return replace(
                command,
                candidate=replace(command.candidate, candidate_id="other-unit"),
            )

    events = []
    engine = LoadEngine(
        ImmediateClient(),
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-unused"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(SchedulerInvariantError, match="ineligible-candidate"):
        await engine.run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), IneligiblePolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.INELIGIBLE_CANDIDATE


@pytest.mark.asyncio
async def test_completion_incompatible_command_publishes_typed_invariant() -> None:
    delegate = _recording_fixed_concurrency_policy(concurrency=1)

    class IncompatiblePolicy(CapacityPolicyStub):
        def decide(self, snapshot):
            if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION:
                return TrialAdmitRequest(snapshot.completion.candidate)
            return delegate.decide(snapshot)

    events = []
    engine = LoadEngine(
        ImmediateClient(),
        EventPublisher(events.append, monotonic_ns=lambda: 0),
        id_factory=iter(["logical-1", "attempt-1"]).__next__,
        clock=OrderedClock(),
    )

    with pytest.raises(SchedulerInvariantError, match="incompatible-cause"):
        await engine.run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), IncompatiblePolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.INCOMPATIBLE_CAUSE
    terminal = [
        event.payload
        for event in events
        if isinstance(event.payload, (RequestCompleted, RequestCancelled))
    ]
    assert len(terminal) == 1
    assert isinstance(terminal[0], RequestCompleted)


@pytest.mark.asyncio
async def test_unknown_completion_command_publishes_typed_invariant() -> None:
    delegate = _recording_fixed_concurrency_policy(concurrency=1)

    class UnknownCompletionPolicy(CapacityPolicyStub):
        def decide(self, snapshot):
            if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION:
                return {"response": "TOP-SECRET"}
            return delegate.decide(snapshot)

    events = []
    with pytest.raises(SchedulerInvariantError, match="unknown-command"):
        await LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), UnknownCompletionPolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.UNKNOWN_COMMAND
    assert "TOP-SECRET" not in repr(failure)


@pytest.mark.asyncio
async def test_unknown_completion_object_cannot_impersonate_candidate_command() -> None:
    delegate = _recording_fixed_concurrency_policy(concurrency=1)

    class UnknownCommand:
        def __init__(self, candidate) -> None:
            self.candidate = candidate

    class UnknownCompletionPolicy(CapacityPolicyStub):
        def decide(self, snapshot):
            if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION:
                return UnknownCommand(snapshot.completion.candidate)
            return delegate.decide(snapshot)

    events = []
    with pytest.raises(SchedulerInvariantError, match="unknown-command"):
        await LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), UnknownCompletionPolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.UNKNOWN_COMMAND


@pytest.mark.asyncio
async def test_known_completion_command_with_wrong_cause_is_incompatible() -> None:
    delegate = _recording_fixed_concurrency_policy(concurrency=1)

    class RetryCompletionPolicy(CapacityPolicyStub):
        def decide(self, snapshot):
            command = delegate.decide(snapshot)
            if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION:
                return TrialRetryRequest(command.completion, 0)
            return command

    events = []
    with pytest.raises(SchedulerInvariantError, match="incompatible-cause"):
        await LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), RetryCompletionPolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.INCOMPATIBLE_CAUSE


@pytest.mark.asyncio
async def test_session_retry_command_requires_retry_policy() -> None:
    delegate = _recording_fixed_active_sessions_policy(active_sessions=1)

    class RetryCompletionPolicy(RecordingPolicy):
        def __init__(self) -> None:
            super().__init__(delegate._delegate)

        def decide(self, snapshot):
            command = delegate.decide(snapshot)
            if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION:
                return TrialRetryRequest(snapshot.completion, 0)
            return command

    events = []
    with pytest.raises(SchedulerInvariantError, match="incompatible-cause"):
        await LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter([f"id-{index}" for index in range(20)]).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_active_sessions_trial(
                TrialSessionFeed(session_count=1, turns=1),
                RetryCompletionPolicy(),
                active_sessions=1,
                max_in_flight=1,
            )
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.INCOMPATIBLE_CAUSE


@pytest.mark.asyncio
async def test_stale_completion_generation_publishes_typed_invariant() -> None:
    delegate = _recording_fixed_concurrency_policy(concurrency=1)

    class StaleCompletionPolicy(CapacityPolicyStub):
        def decide(self, snapshot):
            command = delegate.decide(snapshot)
            if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION:
                return TrialCompleteRequest(
                    replace(command.completion, generation=command.completion.generation + 1)
                )
            return command

    events = []
    with pytest.raises(SchedulerInvariantError, match="stale-generation"):
        await LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(["logical-1", "attempt-1"]).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_concurrency_trial(RecordingFeed(1), StaleCompletionPolicy(), concurrency=1)
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.STALE_GENERATION


@pytest.mark.asyncio
async def test_non_future_defer_publishes_typed_invariant() -> None:
    class InvalidDefer:
        def decide(self, snapshot):
            return DeferRequestDecision(snapshot.request_id, snapshot.now_ns, "invalid")

    events = []
    with pytest.raises(SchedulerInvariantError, match="incompatible-cause"):
        await LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(["logical-1", "attempt-unused"]).__next__,
            clock=OrderedClock(),
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1, admission=InvalidDefer()),
                concurrency=1,
            )
        )

    failure = next(
        event.payload for event in events if isinstance(event.payload, SchedulerInvariantFailed)
    )
    assert failure.code is SchedulerInvariantCode.INCOMPATIBLE_CAUSE


@pytest.mark.asyncio
async def test_deferred_and_buffered_requests_share_the_frozen_unit_bound() -> None:
    class AlwaysDefer:
        def decide(self, snapshot):
            return DeferRequestDecision(snapshot.request_id, 1_000, "not-ready")

    feed = RecordingFeed(100)
    client = ImmediateClient()
    clock = AdvancingClock()
    summary = await LoadEngine(
        client,
        EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            feed,
            _recording_fixed_concurrency_policy(concurrency=3, admission=AlwaysDefer()),
            concurrency=3,
            duration_ns=100,
        )
    )

    _assert_summary_with_buffer_high_water(summary, TrialSummary(3, 0, 0, 0, 0, 0, 3, 0), 3)
    assert feed.fetches == [(3, 1234)]
    assert client.records == []


@pytest.mark.asyncio
async def test_deferred_and_buffered_requests_share_the_frozen_byte_bound() -> None:
    class AlwaysDefer:
        def decide(self, snapshot):
            return DeferRequestDecision(snapshot.request_id, 1_000, "not-ready")

    feed = ByteBoundFeed(100, unit_bytes=700)
    clock = AdvancingClock()
    summary = await LoadEngine(
        ImmediateClient(),
        EventPublisher(lambda _event: None, monotonic_ns=lambda: clock.now),
        clock=clock,
    ).run_trial(
        _fixed_concurrency_trial(
            feed,
            _recording_fixed_concurrency_policy(concurrency=3, admission=AlwaysDefer()),
            concurrency=3,
            duration_ns=100,
        )
    )

    assert summary.expired == 1
    assert feed.fetches == [(3, 1234), (2, 534)]


@pytest.mark.asyncio
async def test_external_cancellation_expires_deferred_logical_request() -> None:
    class AlwaysDefer:
        def decide(self, snapshot):
            return DeferRequestDecision(snapshot.request_id, 1_000, "not-ready")

    clock = ManualClock()
    transitions = []
    events = []
    task = asyncio.create_task(
        LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: clock.now),
            id_factory=iter(["logical-1", "attempt-unused"]).__next__,
            clock=clock,
            lifecycle_observer=lambda _request_id, _previous, current: transitions.append(current),
        ).run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1, admission=AlwaysDefer()),
                concurrency=1,
            )
        )
    )
    for _ in range(10):
        await asyncio.sleep(0)
        if RequestLifecycleState.DEFERRED in transitions:
            break

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert transitions[-1] is RequestLifecycleState.EXPIRED
    terminal = next(
        event.payload for event in events if isinstance(event.payload, RequestAdmissionTerminated)
    )
    assert terminal == RequestAdmissionTerminated(
        "logical-1",
        "source-0",
        AdmissionTerminalOutcome.EXPIRED,
        "trial_cancelled",
    )


@pytest.mark.asyncio
async def test_external_cancellation_cleans_response_observer_task() -> None:
    class TrackingObserver:
        def __init__(self, _context) -> None:
            self.cancelled = asyncio.Event()

        def on_first_output(self, _offset_ns: int) -> None:
            pass

        def on_token(self, _offset_ns: int) -> None:
            pass

        async def finish(self) -> None:
            pass

        async def cancel(self) -> None:
            self.cancelled.set()

    client = BlockingClient()
    observer = TrackingObserver(None)
    engine = LoadEngine(
        client,
        EventPublisher(lambda _event: None),
        response_observers=(
            PluginActivation(
                name="tracking",
                plugin="tracking",
                version="1",
                scope="execution",
                config={},
                criticality="required",
                provides=("response-observer",),
                factory=lambda _context: observer,
            ),
        ),
    )
    task = asyncio.create_task(
        engine.run_trial(
            _fixed_concurrency_trial(
                RecordingFeed(1),
                _recording_fixed_concurrency_policy(concurrency=1),
                concurrency=1,
            )
        )
    )
    await client.started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert observer.cancelled.is_set()


@pytest.mark.asyncio
async def test_invariant_failure_expires_previously_deferred_logical_request() -> None:
    class DeferThenMalformed(CapacityPolicyStub):
        def __init__(self) -> None:
            self.calls = 0

        def decide(self, snapshot):
            self.calls += 1
            if self.calls == 1:
                return TrialDeferRequest(
                    snapshot.candidate,
                    50,
                    "not-ready",
                )
            return {"prompt": "TOP-SECRET"}

    events = []
    with pytest.raises(SchedulerInvariantError, match="unknown-command"):
        await LoadEngine(
            ImmediateClient(),
            EventPublisher(events.append, monotonic_ns=lambda: 0),
            id_factory=iter(["logical-1", "attempt-unused"]).__next__,
            clock=AdvancingClock(),
        ).run_trial(_fixed_concurrency_trial(RecordingFeed(1), DeferThenMalformed(), concurrency=1))

    terminal = next(
        event.payload for event in events if isinstance(event.payload, RequestAdmissionTerminated)
    )
    assert terminal == RequestAdmissionTerminated(
        "logical-1",
        "source-0",
        AdmissionTerminalOutcome.EXPIRED,
        "scheduler_invariant",
    )


@pytest.mark.asyncio
async def test_cycling_feed_stops_at_finite_duration_without_policy_stop() -> None:
    clock = ManualClock()
    client = StepClient(clock, step_ns=60)
    feed = CyclingFeed(1)
    events = []
    engine = LoadEngine(
        client,
        EventPublisher(events.append, monotonic_ns=lambda: clock.now),
        id_factory=iter(f"id-{index}" for index in range(20)).__next__,
        clock=clock,
    )

    summary = await engine.run_trial(
        _fixed_concurrency_trial(
            feed,
            _recording_fixed_concurrency_policy(concurrency=1),
            concurrency=1,
            duration_ns=100,
        )
    )

    assert summary.total == summary.succeeded == summary.attempts == 2
    assert len(client.records) == 2
    assert all(spec.scheduled_offset_ns < 100 for spec in client.records)
    assert feed.fetches and max(units for units, _bytes in feed.fetches) <= 3
