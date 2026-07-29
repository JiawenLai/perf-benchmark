from __future__ import annotations
import asyncio
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from enum import Enum
from typing import Callable
from perf_benchmark.core.events import (
    AdmissionTerminalOutcome,
    AdmissionTerminationReason,
    ClientLagSampled,
    PermitCreated,
    PermitUnmet,
    QueueSampled,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RequestAdmissionTerminated,
    RequestScheduled,
    RequestStarted,
    SchedulerInvariantCode,
    SchedulerInvariantFailed,
    SessionCompleted,
    SessionFailed,
    SessionReady,
    SessionStarted,
    SessionThinking,
    TrialDrainTimedOut,
    TrialDraining,
    RunPhase,
)
from perf_benchmark.core.models import (
    ConversationTraceRef,
    IndependentRequest,
    RequestTemplate,
)
from perf_benchmark.core.runtime import (
    DrainTimeoutError,
    RequestOutcome,
    RequestResult,
    RequestSpec,
)
from perf_benchmark.engine.clock import SystemClock
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.observers import build_response_observer
from perf_benchmark.engine.runtime_state import (
    IndependentTrialState,
    RequestLifecycleDriver,
    RuntimeAttempt,
    RuntimeBoundsError,
    SessionTrialState,
    TrialSummary,
)
from perf_benchmark.engine.trial import (
    AbortTrial,
    ActivateSession,
    AdmitRequest as TrialAdmitRequest,
    AdvanceSession,
    ArrivalMode,
    AttemptCompletionRef,
    CandidateRef,
    CompleteRequest,
    DeferRequest as TrialDeferRequest,
    DispatchTurn,
    EndSession,
    RejectRequest as TrialRejectRequest,
    RetryTurn,
    SchedulingReason,
    SchedulingSnapshot,
    SnapshotCause,
    TrialInput,
)


_TRIAL_CANDIDATE_COMMANDS = (
    ActivateSession,
    TrialAdmitRequest,
    TrialDeferRequest,
    TrialRejectRequest,
    DispatchTurn,
)
_TRIAL_COMPLETION_COMMANDS = (
    CompleteRequest,
    RetryTurn,
    AdvanceSession,
    EndSession,
    AbortTrial,
)
_TRIAL_COMMANDS = _TRIAL_CANDIDATE_COMMANDS + _TRIAL_COMPLETION_COMMANDS


class SchedulerInvariantError(RuntimeError):
    def __init__(self, code: SchedulerInvariantCode) -> None:
        self.code = code
        super().__init__(code.value)


class _AdmissionDisposition(str, Enum):
    ADMITTED = "admitted"
    REJECTED = "rejected"
    DEFERRED = "deferred"


class _PermitUnmetReason(str, Enum):
    MAX_IN_FLIGHT = "max_in_flight"
    CANDIDATE_BOUND = "candidate_bound"
    CANDIDATE_UNAVAILABLE = "candidate_unavailable"
    SOURCE_EXHAUSTED = "source_exhausted"
    ADMISSION_DEFERRED = "admission_deferred"
    ALL_SESSIONS_THINKING = "all_sessions_thinking"
    MAX_ACTIVE_SESSIONS = "max_active_sessions"
    SESSION_ARRIVAL_NOT_DUE = "session_arrival_not_due"
    TRIAL_BOUNDARY = "trial_boundary"


class _SessionTerminalCode(str, Enum):
    DURATION_EXHAUSTED = "duration_exhausted"
    DRAIN_TIMEOUT = "drain_timeout"
    SCHEDULER_INVARIANT = "scheduler_invariant"
    TRIAL_CANCELLED = "trial_cancelled"
    TRIAL_FAILED = "trial_failed"


class _EventLoopLagProbe:
    def __init__(self, interval_s: float) -> None:
        self.interval_s = interval_s
        self.maximum_ns = 0

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        due = loop.time() + self.interval_s
        while True:
            await asyncio.sleep(max(0.0, due - loop.time()))
            now = loop.time()
            self.maximum_ns = max(self.maximum_ns, int(max(0.0, now - due) * 1e9))
            due = now + self.interval_s


class LoadEngine:
    def __init__(
        self,
        client,
        publisher: EventPublisher,
        *,
        id_factory: Callable[[], str] | None = None,
        event_loop_probe_interval_s: float = 0.1,
        clock=None,
        lifecycle_observer=None,
        response_observers=(),
    ) -> None:
        self.client = client
        self.publisher = publisher
        self.id_factory = id_factory or (lambda: uuid.uuid4().hex)
        if event_loop_probe_interval_s <= 0:
            raise ValueError("event loop probe interval must be positive")
        self.event_loop_probe_interval_s = event_loop_probe_interval_s
        self.clock = clock or SystemClock()
        self.lifecycle_observer = lifecycle_observer
        self.response_observers = response_observers

    async def run_trial(self, trial: TrialInput) -> TrialSummary:
        arrival_mode = trial.policy.arrival_mode
        session_trial = trial.limits.max_active_sessions > 0
        if session_trial and arrival_mode not in {
            ArrivalMode.CAPACITY,
            ArrivalMode.PERMIT,
        }:
            raise NotImplementedError(
                "run_trial does not support candidate-driven Session workloads"
            )
        origin_ns = self.clock.monotonic_ns()
        runtime = (
            SessionTrialState(
                limits=trial.limits,
                boundary_ns=(
                    None if trial.duration_ns is None else origin_ns + trial.duration_ns
                ),
                origin_ns=origin_ns,
            )
            if session_trial
            else IndependentTrialState(
                limits=trial.limits,
                boundary_ns=(
                    None if trial.duration_ns is None else origin_ns + trial.duration_ns
                ),
                origin_ns=origin_ns,
            )
        )
        if arrival_mode is ArrivalMode.PERMIT:
            self._schedule_next_trial_permit(trial, runtime)
        lag_probe = _EventLoopLagProbe(self.event_loop_probe_interval_s)
        lag_task = asyncio.create_task(lag_probe.run())
        try:
            await asyncio.sleep(0)
            while True:
                now_ns = self.clock.monotonic_ns()
                runtime.observe_references()
                lag_offset_ns = runtime.take_lag_sample()
                if lag_offset_ns is not None:
                    await self._sample_trial_lag(
                        trial, runtime, lag_offset_ns, now_ns
                    )
                completed = runtime.ordered_completions()

                if not completed and runtime.boundary_reached(now_ns):
                    if arrival_mode is ArrivalMode.PERMIT:
                        await self._terminalize_overdue_trial_permits(trial, runtime)
                    if session_trial:
                        if await self._drain_session_trial_boundary(trial, runtime, now_ns):
                            break
                        continue
                    if await self._drain_trial_boundary(trial, runtime, now_ns):
                        break
                    continue

                if not completed:
                    if session_trial:
                        await self._activate_session_trial_timers(trial, runtime, now_ns)
                    else:
                        runtime.activate_due(now_ns)
                    await self._fill_trial_buffer(trial, runtime, session_trial=session_trial)
                    if not session_trial and arrival_mode is ArrivalMode.CANDIDATE_DUE:
                        self._schedule_next_candidate_arrival(trial, runtime)
                    completed = runtime.ordered_completions()

                if completed:
                    if session_trial:
                        await self._complete_session_trial_attempt(
                            trial, runtime, now_ns, completed[0]
                        )
                    else:
                        await self._complete_trial_attempt(
                            trial, runtime, now_ns, completed[0]
                        )
                    continue

                if session_trial:
                    if runtime.is_idle() and trial.cursor.exhausted():
                        break

                if (
                    session_trial
                    and arrival_mode is ArrivalMode.CAPACITY
                    and runtime.has_capacity_decision()
                ):
                    await self._apply_session_trial_decision(trial, runtime, now_ns)
                    continue

                if (
                    arrival_mode is ArrivalMode.PERMIT
                    and runtime.permit_due(now_ns)
                ):
                    if session_trial:
                        await self._apply_session_trial_permit(
                            trial, runtime, now_ns
                        )
                    else:
                        await self._apply_trial_permit(trial, runtime, now_ns)
                    continue

                if (
                    not session_trial
                    and arrival_mode is ArrivalMode.CANDIDATE_DUE
                    and runtime.candidate_arrival_due(now_ns)
                ):
                    disposition = await self._apply_trial_admission(
                        trial, runtime, now_ns
                    )
                    if disposition is not _AdmissionDisposition.DEFERRED:
                        runtime.schedule_lag_sample(runtime.consume_candidate_arrival())
                    continue

                if (
                    not session_trial
                    and arrival_mode is ArrivalMode.CAPACITY
                    and runtime.has_buffered
                    and runtime.in_flight < trial.limits.max_in_flight
                ):
                    await self._apply_trial_admission(trial, runtime, now_ns)
                    continue

                if (
                    not session_trial
                    and trial.cursor.exhausted()
                    and not runtime.has_buffered
                    and not runtime.has_deferred
                ):
                    if not runtime.has_attempts:
                        if runtime.next_permit_offset_ns is None:
                            break
                    else:
                        await self._wait_for_source_drain(trial, runtime, now_ns)
                        continue

                progress = (
                    await self._wait_for_session_trial_progress(trial, runtime)
                    if session_trial
                    else await self._wait_for_trial_progress(trial, runtime)
                )
                if not progress:
                    break
            if runtime.drain_deadline_ns is None:
                await self._begin_trial_drain(trial, runtime)
        except BaseException as error:
            if session_trial:
                await self._settle_session_trial_cleanup_attempts(
                    trial, runtime, error
                )
                await self._fail_remaining_trial_sessions(
                    trial,
                    runtime,
                    self._session_cleanup_error_code(error),
                    primary_error=error,
                )
            else:
                await runtime.cancel_attempts()
                await self._expire_identified_trial_requests(
                    trial, runtime, self._trial_cleanup_reason(error)
                )
            raise
        finally:
            await self._finish_trial_lag_probe(runtime, lag_probe, lag_task)
            runtime.clear_transient_references()

        if not session_trial:
            return replace(
                runtime.final_snapshot(), max_buffered_units=0, max_buffered_mb=0.0
            )
        return runtime.final_snapshot()

    @staticmethod
    def _schedule_next_candidate_arrival(trial, runtime) -> None:
        if runtime.has_scheduled_candidate_arrival() or not runtime.has_buffered:
            return
        candidate = runtime.head_candidate
        due_offset_ns = trial.policy.next_arrival_ns(candidate)
        if due_offset_ns < 0:
            raise ValueError("candidate arrival due offset must not be negative")
        runtime.schedule_candidate_arrival(due_offset_ns)

    @staticmethod
    def _schedule_next_trial_permit(trial, runtime) -> None:
        due_offset_ns = trial.policy.next_arrival_ns()
        if due_offset_ns < 0:
            raise ValueError("arrival due offset must not be negative")
        next_permit_offset_ns = (
            due_offset_ns
            if trial.duration_ns is None or due_offset_ns < trial.duration_ns
            else None
        )
        runtime.schedule_permit(next_permit_offset_ns)

    async def _terminalize_overdue_trial_permits(self, trial, runtime) -> None:
        due_offset_ns = (
            runtime.finish_permit()
            if isinstance(runtime, SessionTrialState)
            else None
        )
        if due_offset_ns is not None:
            await self._publish_unmet_trial_permit(
                trial,
                runtime,
                due_offset_ns,
                _PermitUnmetReason.TRIAL_BOUNDARY,
            )
        while runtime.next_permit_offset_ns is not None:
            due_offset_ns = runtime.take_permit()
            await self.publisher.publish(
                trial.run_id, trial.trial_id, PermitCreated(due_offset_ns)
            )
            await self._publish_unmet_trial_permit(
                trial,
                runtime,
                due_offset_ns,
                _PermitUnmetReason.TRIAL_BOUNDARY,
            )
            self._schedule_next_trial_permit(trial, runtime)

    async def _apply_trial_permit(self, trial, runtime, now_ns: int) -> None:
        due_offset_ns = runtime.take_permit()
        stop_permits = False
        await self.publisher.publish(
            trial.run_id, trial.trial_id, PermitCreated(due_offset_ns)
        )
        if runtime.in_flight >= trial.limits.max_in_flight:
            await self._publish_unmet_trial_permit(
                trial, runtime, due_offset_ns, _PermitUnmetReason.MAX_IN_FLIGHT
            )
        elif not runtime.has_buffered:
            reason = self._unavailable_trial_candidate_reason(trial, runtime)
            await self._publish_unmet_trial_permit(
                trial,
                runtime,
                due_offset_ns,
                reason,
            )
            stop_permits = (
                reason is _PermitUnmetReason.SOURCE_EXHAUSTED
                and trial.duration_ns is None
            )
        else:
            disposition = await self._apply_trial_admission(trial, runtime, now_ns)
            if disposition is _AdmissionDisposition.DEFERRED:
                await self._publish_unmet_trial_permit(
                    trial,
                    runtime,
                    due_offset_ns,
                    _PermitUnmetReason.ADMISSION_DEFERRED,
                )
            elif disposition is _AdmissionDisposition.ADMITTED:
                runtime.schedule_lag_sample(due_offset_ns)
        if not stop_permits:
            self._schedule_next_trial_permit(trial, runtime)

    async def _apply_session_trial_permit(self, trial, runtime, now_ns: int) -> None:
        due_offset_ns, created = runtime.begin_permit()
        if created:
            await self.publisher.publish(
                trial.run_id, trial.trial_id, PermitCreated(due_offset_ns)
            )
        stop_permits = False
        if runtime.in_flight >= trial.limits.max_in_flight:
            await self._publish_unmet_trial_permit(
                trial, runtime, due_offset_ns, _PermitUnmetReason.MAX_IN_FLIGHT
            )
            runtime.finish_permit()
        else:
            view = runtime.view()
            candidate, ready = runtime.permit_candidates()
            if candidate is not None and now_ns < (
                runtime.origin_ns + trial.policy.session_candidate_due_ns(candidate)
            ):
                candidate = None
            can_activate = candidate is not None
            if can_activate or ready:
                command, activated = await self._apply_session_trial_decision(
                    trial,
                    runtime,
                    now_ns,
                    cause=SnapshotCause.SESSION_PERMIT,
                    candidate=candidate,
                    ready=ready,
                )
                if isinstance(command, DispatchTurn):
                    runtime.schedule_lag_sample(due_offset_ns)
                    runtime.finish_permit()
                elif isinstance(command, ActivateSession):
                    if not runtime.retain_permit_turn(activated):
                        await self._publish_unmet_trial_permit(
                            trial,
                            runtime,
                            due_offset_ns,
                            _PermitUnmetReason.CANDIDATE_UNAVAILABLE,
                        )
                        runtime.finish_permit()
            else:
                reason = self._unavailable_session_trial_reason(
                    trial, runtime
                )
                if (
                    reason is _PermitUnmetReason.CANDIDATE_UNAVAILABLE
                    and view.buffered
                    and view.active < trial.limits.max_active_sessions
                ):
                    reason = _PermitUnmetReason.SESSION_ARRIVAL_NOT_DUE
                await self._publish_unmet_trial_permit(
                    trial, runtime, due_offset_ns, reason
                )
                stop_permits = (
                    reason is _PermitUnmetReason.SOURCE_EXHAUSTED
                    and trial.duration_ns is None
                )
                runtime.finish_permit()
        if not runtime.permit_due(now_ns) and not stop_permits:
            self._schedule_next_trial_permit(trial, runtime)

    async def _publish_unmet_trial_permit(
        self,
        trial,
        runtime,
        due_offset_ns: int,
        reason: _PermitUnmetReason,
    ) -> None:
        runtime.record_unmet_permit()
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            PermitUnmet(due_offset_ns, reason.value),
        )

    @staticmethod
    def _unavailable_trial_candidate_reason(trial, runtime) -> _PermitUnmetReason:
        if runtime.at_candidate_bound():
            return _PermitUnmetReason.CANDIDATE_BOUND
        if trial.cursor.exhausted():
            return _PermitUnmetReason.SOURCE_EXHAUSTED
        return _PermitUnmetReason.CANDIDATE_UNAVAILABLE

    @staticmethod
    def _unavailable_session_trial_reason(trial, runtime) -> _PermitUnmetReason:
        view = runtime.view()
        if view.thinking and not view.ready:
            return _PermitUnmetReason.ALL_SESSIONS_THINKING
        if view.buffered and view.candidate is None:
            return _PermitUnmetReason.MAX_ACTIVE_SESSIONS
        if not view.active and not view.buffered and trial.cursor.exhausted():
            return _PermitUnmetReason.SOURCE_EXHAUSTED
        return _PermitUnmetReason.CANDIDATE_UNAVAILABLE

    async def _drain_trial_boundary(self, trial, runtime, now_ns: int) -> bool:
        if runtime.begin_drain(now_ns, trial.drain_timeout_ns):
            await self._begin_trial_drain(trial, runtime)
            await self._publish_expired_trial_requests(
                trial,
                runtime,
                runtime.expire_pending(),
                AdmissionTerminationReason.TRIAL_BOUNDARY,
            )
        if not runtime.has_attempts:
            return True
        if now_ns >= runtime.drain_deadline_ns:
            pending_count = runtime.in_flight
            timeout_s = trial.drain_timeout_ns / 1e9
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                TrialDrainTimedOut(pending_count, timeout_s),
            )
            await runtime.cancel_attempts()
            raise DrainTimeoutError(pending_count, timeout_s)
        await self._record_trial_wait(
            runtime,
            self._wait_for_trial_work(
                runtime.attempt_tasks(), runtime.drain_deadline_ns
            ),
        )
        return False

    async def _activate_session_trial_timers(self, trial, runtime, now_ns: int) -> None:
        for candidate in runtime.activate_due(now_ns):
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionReady(candidate.session_id, candidate.candidate_id),
            )

    async def _apply_session_trial_decision(
        self,
        trial,
        runtime,
        now_ns: int,
        *,
        cause: SnapshotCause = SnapshotCause.SESSION_SELECTION,
        candidate=None,
        ready=None,
    ):
        if candidate is None and cause is SnapshotCause.SESSION_SELECTION:
            candidate = runtime.view().candidate
        selection = runtime.view()
        command = trial.policy.decide(
            SchedulingSnapshot(
                cause,
                now_ns - runtime.origin_ns,
                selection.in_flight,
                selection.active,
                candidate=candidate,
                ready=selection.ready if ready is None else tuple(ready),
            )
        )
        activated = None
        if isinstance(command, ActivateSession):
            if candidate is None or command.candidate != candidate:
                await self._raise_trial_invariant(
                    trial,
                    self._trial_candidate_invariant(command, candidate or command.candidate),
                    candidate,
                )
            activated = await self._activate_trial_session(trial, runtime)
        elif isinstance(command, DispatchTurn):
            if command.candidate not in selection.ready:
                expected = selection.ready[0] if selection.ready else command.candidate
                await self._raise_trial_invariant(
                    trial,
                    self._trial_candidate_invariant(command, expected),
                    expected,
                )
            await self._dispatch_trial_turn(trial, runtime, command.candidate)
        else:
            expected = candidate or (selection.ready[0] if selection.ready else None)
            await self._raise_trial_invariant(
                trial,
                (
                    SchedulerInvariantCode.UNKNOWN_COMMAND
                    if not isinstance(command, _TRIAL_COMMANDS)
                    else SchedulerInvariantCode.INCOMPATIBLE_CAUSE
                ),
                expected,
            )
        await self._publish_session_trial_queue(trial, runtime)
        return command, activated

    async def _activate_trial_session(self, trial, runtime) -> CandidateRef | None:
        options = trial.policy.session_options
        session_id = self.id_factory()
        activation = runtime.activate(
            session_id,
            skip_first_turn=options.skip_first_turn,
            max_request_turns=options.max_request_turns,
            has_warmed_first_turn=options.has_warmed_first_turn,
        )
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SessionStarted(session_id, activation.unit_id),
        )
        if options.has_warmed_first_turn and activation.next_ordinal < activation.end_ordinal:
            first_turn = await trial.cursor.fetch_turn_async(activation.unit_id, 0)
            trial.policy.seed_session_context(
                activation.context_state, first_turn, activation.unit_id
            )
            runtime.observe_context(session_id)
        if activation.next_ordinal >= activation.end_ordinal:
            await self.publisher.publish(
                trial.run_id, trial.trial_id, SessionCompleted(session_id, 0)
            )
            runtime.terminate_session(session_id, succeeded=True)
            return None
        turn = await trial.cursor.fetch_turn_async(
            activation.unit_id, activation.next_ordinal
        )
        turn_candidate = runtime.ready_turn(session_id, turn)
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SessionReady(session_id, turn_candidate.candidate_id),
        )
        return turn_candidate

    async def _dispatch_trial_turn(self, trial, runtime, candidate: CandidateRef) -> None:
        try:
            session = runtime.begin_turn(candidate)
        except ValueError:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.INELIGIBLE_CANDIDATE, candidate
            )
        is_new_request = session.request_id is None
        request_input = session.request_input
        if request_input is None:
            request_input = trial.policy.build_session_input(
                session.context_state, session.turn
            )
            runtime.observe_context(session.session_id)
        spec = self._make_spec(
            trial.run_id,
            trial.trial_id,
            session.turn.request,
            request_input,
            session.session_id,
            session.turn.turn_id,
            session.request_id,
        )
        runtime.prepare_request(
            session.session_id, request_input, request_id=spec.request_id
        )
        task = await self._start_request(
            trial.run_id,
            trial.trial_id,
            spec,
            publish_result=False,
        )
        runtime.register_attempt(
            task, candidate, new_request=is_new_request
        )

    async def _publish_session_trial_queue(self, trial, runtime) -> None:
        view = runtime.view()
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            QueueSampled(view.buffered, len(view.ready), view.active, view.in_flight),
        )

    async def _fill_trial_buffer(self, trial, runtime, *, session_trial: bool) -> None:
        fetch_units, remaining_bytes = runtime.buffer_capacity()
        if fetch_units <= 0 or remaining_bytes <= 0 or trial.cursor.exhausted():
            return
        fetched = await trial.cursor.fetch_units_async(
            fetch_units, remaining_bytes
        )
        if len(fetched) > fetch_units:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
            )
        historical_ns = (
            self._historical_session_started_ns
            if session_trial
            else (
                self._historical_created_ns
                if trial.policy.arrival_mode is ArrivalMode.CANDIDATE_DUE
                else None
            )
        )
        try:
            runtime.buffer(fetched, historical_ns=historical_ns)
        except RuntimeBoundsError:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
            )

    @staticmethod
    def _historical_created_ns(unit: IndependentRequest) -> int | None:
        return LoadEngine._historical_ns(
            unit, unit.request.historical_created_at, "replay request", "created"
        )

    @staticmethod
    def _historical_session_started_ns(unit: ConversationTraceRef) -> int | None:
        return LoadEngine._historical_ns(
            unit, unit.historical_started_at, "Session", "start"
        )

    @staticmethod
    def _historical_ns(unit, timestamp, label: str, moment: str) -> int | None:
        if timestamp is None:
            return None
        if not isinstance(timestamp, datetime):
            raise ValueError(
                f"historical {label} has invalid {moment} time: {unit.unit_id}"
            )
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        try:
            delta = timestamp.astimezone(timezone.utc) - datetime(
                1970, 1, 1, tzinfo=timezone.utc
            )
        except (OverflowError, OSError, ValueError) as error:
            raise ValueError(
                f"historical {label} has invalid {moment} time: {unit.unit_id}"
            ) from error
        seconds = delta.days * 86_400 + delta.seconds
        return seconds * 1_000_000_000 + delta.microseconds * 1_000

    async def _sample_trial_lag(
        self, trial, runtime, due_offset_ns: int, observed_ns: int
    ) -> None:
        lag_ns = max(0, observed_ns - (runtime.origin_ns + due_offset_ns))
        runtime.record_dispatch_lag(lag_ns)
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            ClientLagSampled(due_offset_ns, lag_ns),
        )

    async def _complete_trial_attempt(
        self, trial, runtime, now_ns, attempt: RuntimeAttempt
    ) -> None:
        result = attempt.task.result()
        completion = AttemptCompletionRef(
            result.spec.attempt_id,
            generation=attempt.candidate.generation,
            candidate=attempt.candidate,
            succeeded=result.outcome is RequestOutcome.SUCCESS,
        )
        command = trial.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.ATTEMPT_COMPLETION,
                now_ns,
                runtime.in_flight,
                0,
                completion=completion,
            )
        )
        await self._record_and_publish_trial_result(
            trial, runtime, result, record_before_publish=False
        )
        runtime.complete_attempt(attempt, result)
        if command != CompleteRequest(completion):
            await self._raise_trial_invariant(
                trial,
                self._trial_completion_invariant(command, completion),
                attempt.candidate,
            )

    async def _complete_session_trial_attempt(
        self, trial, runtime, now_ns, attempt: RuntimeAttempt
    ) -> None:
        result = attempt.task.result()
        try:
            session = runtime.session_turn(attempt.candidate.session_id)
        except ValueError:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.INELIGIBLE_CANDIDATE, attempt.candidate
            )
        completion = AttemptCompletionRef(
            result.spec.attempt_id,
            generation=attempt.candidate.generation,
            candidate=attempt.candidate,
            succeeded=result.outcome is RequestOutcome.SUCCESS,
            turn_failures=session.turn_failures,
            has_next_turn=session.next_ordinal + 1 < session.end_ordinal,
        )
        selection = runtime.view()
        command = trial.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.ATTEMPT_COMPLETION,
                now_ns,
                selection.in_flight,
                selection.active,
                completion=completion,
            )
        )
        valid_types = (AdvanceSession, EndSession, RetryTurn, AbortTrial)
        if (
            not isinstance(command, valid_types)
            or not isinstance(command.completion, AttemptCompletionRef)
            or command.completion != completion
        ):
            await self._raise_trial_invariant(
                trial,
                self._session_completion_invariant(command, completion),
                attempt.candidate,
            )
        runtime.release_attempt(attempt)
        boundary_closed = runtime.boundary_reached(now_ns)
        if boundary_closed and isinstance(command, (RetryTurn, AdvanceSession)):
            await self._record_and_publish_trial_result(trial, runtime, result)
            if result.outcome is RequestOutcome.SUCCESS:
                session = runtime.record_turn_success(session.session_id)
                trial.policy.absorb_session_result(
                    session.context_state, session.turn, result
                )
                runtime.observe_context(session.session_id)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionFailed(
                    session.session_id,
                    session.turns_completed,
                    _SessionTerminalCode.DURATION_EXHAUSTED.value,
                ),
            )
            runtime.terminate_session(session.session_id, succeeded=False)
        elif isinstance(command, RetryTurn):
            session, candidate = runtime.record_turn_retry(session.session_id)
            await self._publish_result(
                trial.run_id, trial.trial_id, result, logical_terminal=False
            )
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                RequestRetried(result.spec.request_id, result.spec.attempt_id),
            )
            await self._schedule_trial_turn_readiness(
                trial,
                runtime,
                session,
                session.turn,
                session.turn,
                result,
                now_ns,
                candidate,
            )
        else:
            await self._record_and_publish_trial_result(trial, runtime, result)
            if result.outcome is RequestOutcome.SUCCESS:
                session = runtime.record_turn_success(session.session_id)
                trial.policy.absorb_session_result(
                    session.context_state, session.turn, result
                )
                runtime.observe_context(session.session_id)
            if isinstance(command, AdvanceSession):
                await self._advance_trial_session(
                    trial, runtime, session, result, now_ns
                )
            else:
                await self._terminate_trial_session(
                    trial, runtime, session, result, command
                )
        await self._publish_session_trial_queue(trial, runtime)

    @classmethod
    def _session_completion_invariant(cls, command, expected) -> SchedulerInvariantCode:
        return cls._completion_reference_invariant(
            command, expected, SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        )

    async def _advance_trial_session(
        self, trial, runtime, session, result, now_ns: int
    ) -> None:
        current_turn = session.turn
        next_turn = await trial.cursor.fetch_turn_async(
            session.unit_id, session.next_ordinal + 1
        )
        candidate = runtime.advance_turn(session.session_id, next_turn)
        await self._schedule_trial_turn_readiness(
            trial,
            runtime,
            session,
            current_turn,
            next_turn,
            result,
            now_ns,
            candidate,
        )

    async def _schedule_trial_turn_readiness(
        self,
        trial,
        runtime,
        session,
        current_turn,
        next_turn,
        result,
        now_ns: int,
        candidate,
    ) -> None:
        delay_ns = trial.policy.session_think_time_ns(
            current_turn, next_turn, result
        )
        if delay_ns < 0:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.INCOMPATIBLE_CAUSE, candidate
            )
        if delay_ns == 0:
            runtime.schedule_turn(candidate, due_ns=None)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionReady(session.session_id, candidate.candidate_id),
            )
            return
        due_ns = now_ns + delay_ns
        runtime.schedule_turn(candidate, due_ns=due_ns)
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SessionThinking(session.session_id, due_ns),
        )

    async def _terminate_trial_session(
        self, trial, runtime, session, result, command
    ) -> None:
        if isinstance(command, AbortTrial):
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionFailed(
                    session.session_id, session.turns_completed, result.error_code
                ),
            )
            runtime.terminate_session(session.session_id, succeeded=False)
            raise RuntimeError(
                f"Session error policy aborted Trial after {result.error_code}"
            )
        if result.outcome is RequestOutcome.SUCCESS or (
            isinstance(command, EndSession)
            and command.reason is SchedulingReason.COMPLETED_AFTER_SKIPPED_TURN
        ):
            payload = SessionCompleted(session.session_id, session.turns_completed)
            succeeded = True
        else:
            payload = SessionFailed(
                session.session_id, session.turns_completed, result.error_code
            )
            succeeded = False
        await self.publisher.publish(trial.run_id, trial.trial_id, payload)
        runtime.terminate_session(session.session_id, succeeded=succeeded)

    async def _apply_trial_admission(
        self, trial, runtime, now_ns: int
    ) -> _AdmissionDisposition:
        candidate = runtime.head_candidate
        command = trial.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.INDEPENDENT_ADMISSION,
                now_ns,
                runtime.in_flight,
                0,
                candidate=candidate,
            )
        )
        valid_command = (
            isinstance(command, (TrialAdmitRequest, TrialDeferRequest, TrialRejectRequest))
            and command.candidate == candidate
        )
        if not valid_command:
            await self._raise_trial_invariant(
                trial,
                self._trial_candidate_invariant(command, candidate),
                candidate,
            )
        admission = runtime.begin_admission(
            request_id_factory=self.id_factory,
            lifecycle_observer=self.lifecycle_observer,
        )
        if isinstance(command, TrialRejectRequest):
            terminal = runtime.reject(admission)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                RequestAdmissionTerminated(
                    terminal.request_id,
                    terminal.source_request_id,
                    AdmissionTerminalOutcome.REJECTED,
                    command.reason.value,
                ),
            )
            runtime.release_rejected(admission)
            return _AdmissionDisposition.REJECTED
        if isinstance(command, TrialDeferRequest):
            if command.due_ns <= now_ns:
                await self._raise_trial_invariant(
                    trial,
                    SchedulerInvariantCode.INCOMPATIBLE_CAUSE,
                    admission.candidate,
                )
            runtime.defer(admission, due_ns=command.due_ns, now_ns=now_ns)
            return _AdmissionDisposition.DEFERRED
        runtime.admit(admission)
        spec = self._make_spec(
            trial.run_id,
            trial.trial_id,
            admission.unit.request,
            admission.unit.request.input,
            request_id=admission.request_id,
        )
        try:
            task = await self._start_request(
                trial.run_id,
                trial.trial_id,
                spec,
                lifecycle=admission.lifecycle,
                publish_result=False,
            )
        except BaseException:
            await self._publish_cancelled_request(
                trial.run_id, trial.trial_id, spec, admission.lifecycle
            )
            raise
        runtime.register_attempt(task, admission.candidate)
        return _AdmissionDisposition.ADMITTED

    @staticmethod
    def _trial_candidate_invariant(command, expected: CandidateRef):
        if not isinstance(command, _TRIAL_COMMANDS):
            return SchedulerInvariantCode.UNKNOWN_COMMAND
        candidate = getattr(command, "candidate", None)
        if not isinstance(candidate, CandidateRef):
            return (
                SchedulerInvariantCode.INCOMPATIBLE_CAUSE
                if isinstance(command, _TRIAL_COMPLETION_COMMANDS)
                else SchedulerInvariantCode.UNKNOWN_COMMAND
            )
        if (
            candidate.candidate_id != expected.candidate_id
            or candidate.kind is not expected.kind
            or candidate.session_id != expected.session_id
        ):
            return SchedulerInvariantCode.INELIGIBLE_CANDIDATE
        if candidate.generation != expected.generation:
            return SchedulerInvariantCode.STALE_GENERATION
        return SchedulerInvariantCode.INCOMPATIBLE_CAUSE

    @classmethod
    def _trial_completion_invariant(cls, command, expected: AttemptCompletionRef):
        if not isinstance(command, _TRIAL_COMMANDS):
            return SchedulerInvariantCode.UNKNOWN_COMMAND
        if isinstance(command, CompleteRequest):
            return cls._completion_reference_invariant(
                command, expected, SchedulerInvariantCode.UNKNOWN_COMMAND
            )
        if isinstance(command, _TRIAL_COMPLETION_COMMANDS):
            return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        return cls._trial_candidate_invariant(command, expected.candidate)

    @classmethod
    def _completion_reference_invariant(cls, command, expected, malformed):
        if not isinstance(command, _TRIAL_COMMANDS):
            return SchedulerInvariantCode.UNKNOWN_COMMAND
        completion = getattr(command, "completion", None)
        if not isinstance(completion, AttemptCompletionRef):
            return malformed
        candidate_code = cls._trial_candidate_invariant(
            TrialAdmitRequest(completion.candidate), expected.candidate
        )
        if candidate_code is not SchedulerInvariantCode.INCOMPATIBLE_CAUSE:
            return candidate_code
        if completion.attempt_id != expected.attempt_id:
            return SchedulerInvariantCode.INELIGIBLE_CANDIDATE
        if completion.generation != expected.generation:
            return SchedulerInvariantCode.STALE_GENERATION
        return SchedulerInvariantCode.INCOMPATIBLE_CAUSE

    async def _wait_for_trial_progress(self, trial, runtime) -> bool:
        due_ns = runtime.next_progress_due_ns()
        if runtime.has_attempts:
            if due_ns is None:
                await self._record_trial_wait(
                    runtime,
                    asyncio.wait(
                        runtime.attempt_tasks(), return_when=asyncio.FIRST_COMPLETED
                    ),
                )
            else:
                await self._record_trial_wait(
                    runtime, self._wait_for_trial_work(runtime.attempt_tasks(), due_ns)
                )
            return True
        if runtime.has_buffered:
            if due_ns is not None:
                await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
                return True
            raise RuntimeError("fixed-concurrency Trial made no scheduling progress")
        if runtime.has_deferred:
            await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
            return True
        if trial.cursor.exhausted():
            if runtime.next_permit_offset_ns is not None:
                await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
                return True
            return False
        raise RuntimeError("bounded cursor returned no units before exhaustion")

    async def _wait_for_session_trial_progress(self, trial, runtime) -> bool:
        due_ns = runtime.next_progress_due_ns()
        view = runtime.view()
        if view.in_flight:
            if due_ns is None:
                await self._record_trial_wait(
                    runtime,
                    asyncio.wait(
                        runtime.attempt_tasks(), return_when=asyncio.FIRST_COMPLETED
                    ),
                )
            else:
                await self._record_trial_wait(
                    runtime, self._wait_for_trial_work(runtime.attempt_tasks(), due_ns)
                )
            return True
        if view.thinking:
            await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
            return True
        if view.active or view.buffered or view.ready:
            if due_ns is not None:
                await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
                return True
            raise RuntimeError("Session Trial made no scheduling progress")
        if trial.cursor.exhausted():
            return False
        raise RuntimeError("bounded cursor returned no Sessions before exhaustion")

    async def _drain_session_trial_boundary(self, trial, runtime, now_ns: int) -> bool:
        if runtime.begin_drain(now_ns, trial.drain_timeout_ns):
            await self._begin_trial_drain(trial, runtime)
            await self._expire_non_in_flight_trial_sessions(trial, runtime)
            runtime.clear_pending_sessions()
        if not runtime.in_flight:
            return True
        if now_ns >= runtime.drain_deadline_ns:
            pending_count = runtime.in_flight
            timeout_s = trial.drain_timeout_ns / 1e9
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                TrialDrainTimedOut(pending_count, timeout_s),
            )
            await runtime.cancel_attempts()
            await self._fail_remaining_trial_sessions(
                trial, runtime, _SessionTerminalCode.DRAIN_TIMEOUT
            )
            raise DrainTimeoutError(pending_count, timeout_s)
        await self._record_trial_wait(
            runtime,
            self._wait_for_trial_work(runtime.attempt_tasks(), runtime.drain_deadline_ns),
        )
        return False

    async def _begin_trial_drain(self, trial, runtime) -> None:
        if self.publisher.default_phase is not RunPhase.WARMUP:
            await self.publisher.change_phase(trial.run_id, trial.trial_id, RunPhase.DRAIN)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                TrialDraining(
                    runtime.in_flight
                ),
            )

    async def _wait_for_source_drain(self, trial, runtime, now_ns: int) -> None:
        source_drain_deadline_ns = runtime.ensure_source_drain_deadline(
            now_ns, trial.drain_timeout_ns
        )
        await asyncio.sleep(0)
        if runtime.ordered_completions():
            return
        due_ns = source_drain_deadline_ns
        if runtime.next_permit_offset_ns is not None:
            due_ns = min(due_ns, runtime.origin_ns + runtime.next_permit_offset_ns)
        timer = asyncio.create_task(self.clock.sleep_until(due_ns))
        waiters = (*runtime.attempt_tasks(), timer)
        done = None
        try:
            done, _pending = await self._record_trial_wait(
                runtime,
                asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED),
            )
        finally:
            if done is None or timer not in done:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
        if runtime.ordered_completions():
            return
        if timer in done and due_ns == source_drain_deadline_ns:
            pending_count = runtime.in_flight
            timeout_s = trial.drain_timeout_ns / 1e9
            await self._begin_trial_drain(trial, runtime)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                TrialDrainTimedOut(pending_count, timeout_s),
            )
            await runtime.cancel_attempts()
            raise DrainTimeoutError(pending_count, timeout_s)

    @staticmethod
    async def _record_trial_wait(runtime, awaitable):
        wait_started = time.perf_counter_ns()
        try:
            return await awaitable
        finally:
            elapsed_ns = time.perf_counter_ns() - wait_started
            runtime.record_scheduler_wait(elapsed_ns)

    @staticmethod
    async def _finish_trial_lag_probe(runtime, probe, task) -> None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        runtime.record_event_loop_lag(probe.maximum_ns)

    async def _expire_non_in_flight_trial_sessions(self, trial, runtime) -> None:
        for terminal in runtime.idle_session_terminals():
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionFailed(
                    terminal.session_id,
                    terminal.turns_completed,
                    _SessionTerminalCode.DURATION_EXHAUSTED.value,
                ),
            )
            runtime.terminate_session(terminal.session_id, succeeded=False)

    async def _fail_remaining_trial_sessions(
        self,
        trial,
        runtime,
        error_code: _SessionTerminalCode,
        *,
        primary_error: BaseException | None = None,
    ) -> None:
        for terminal in runtime.session_terminals():
            published = False
            try:
                await self.publisher.publish(
                    trial.run_id,
                    trial.trial_id,
                    SessionFailed(
                        terminal.session_id, terminal.turns_completed, error_code.value
                    ),
                )
                published = True
            except BaseException as cleanup_error:
                if primary_error is None:
                    raise
                self._annotate_session_cleanup_error(
                    primary_error,
                    cleanup_error,
                    stage="session-terminal",
                )
            finally:
                if primary_error is not None or published:
                    runtime.terminate_session(terminal.session_id, succeeded=False)
        runtime.clear_pending_sessions()

    async def _settle_session_trial_cleanup_attempts(
        self, trial, runtime, primary_error: BaseException
    ) -> None:
        for attempt in await runtime.settle_attempts():
            task = attempt.task
            if task.cancelled():
                runtime.release_attempt(attempt)
                continue
            try:
                result = task.result()
            except BaseException as cleanup_error:
                self._annotate_session_cleanup_error(
                    primary_error,
                    cleanup_error,
                    stage=f"attempt-{attempt.dispatch_sequence}",
                )
            else:
                try:
                    await self._record_and_publish_trial_result(trial, runtime, result)
                except BaseException as cleanup_error:
                    self._annotate_session_cleanup_error(
                        primary_error,
                        cleanup_error,
                        stage=f"attempt-fact-{attempt.dispatch_sequence}",
                    )
            runtime.release_attempt(attempt)

    async def _record_and_publish_trial_result(
        self, trial, runtime, result, *, record_before_publish: bool = True
    ) -> None:
        if record_before_publish:
            runtime.record_result(result)
        await self._publish_result(trial.run_id, trial.trial_id, result)

    @staticmethod
    def _annotate_session_cleanup_error(
        primary_error: BaseException, cleanup_error: BaseException, *, stage: str
    ) -> None:
        note = f"Session cleanup {stage} failed: {type(cleanup_error).__name__}"
        add_note = getattr(primary_error, "add_note", None)
        if add_note is not None:
            add_note(note)
            return
        diagnostic = RuntimeError(note)
        diagnostic.__context__ = primary_error.__context__
        primary_error.__context__ = diagnostic

    @staticmethod
    def _session_cleanup_error_code(error: BaseException) -> _SessionTerminalCode:
        if isinstance(error, asyncio.CancelledError):
            return _SessionTerminalCode.TRIAL_CANCELLED
        if isinstance(error, SchedulerInvariantError):
            return _SessionTerminalCode.SCHEDULER_INVARIANT
        if isinstance(error, DrainTimeoutError):
            return _SessionTerminalCode.DRAIN_TIMEOUT
        return _SessionTerminalCode.TRIAL_FAILED

    async def _wait_for_trial_work(self, attempts, due_ns: int) -> None:
        timer = asyncio.create_task(self.clock.sleep_until(due_ns))
        done = None
        try:
            done, _pending = await asyncio.wait(
                (*attempts, timer), return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            if done is None or timer not in done:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
        if timer in done:
            await timer

    async def _expire_identified_trial_requests(
        self, trial, runtime, reason: AdmissionTerminationReason
    ) -> None:
        await self._publish_expired_trial_requests(
            trial, runtime, runtime.expire_pending(), reason
        )

    async def _publish_expired_trial_requests(
        self, trial, runtime, terminals, reason: AdmissionTerminationReason
    ) -> None:
        primary_error = None
        try:
            for terminal in terminals:
                try:
                    await self.publisher.publish(
                        trial.run_id,
                        trial.trial_id,
                        RequestAdmissionTerminated(
                            terminal.request_id,
                            terminal.source_request_id,
                            AdmissionTerminalOutcome.EXPIRED,
                            reason.value,
                        ),
                    )
                except BaseException as error:
                    if primary_error is None:
                        primary_error = error
        finally:
            runtime.release_expired()
        if primary_error is not None:
            raise primary_error

    @staticmethod
    def _trial_cleanup_reason(error: BaseException) -> AdmissionTerminationReason:
        if isinstance(error, asyncio.CancelledError):
            return AdmissionTerminationReason.TRIAL_CANCELLED
        if isinstance(error, SchedulerInvariantError):
            return AdmissionTerminationReason.SCHEDULER_INVARIANT
        return AdmissionTerminationReason.TRIAL_FAILED

    async def _raise_trial_invariant(self, trial, code, candidate) -> None:
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SchedulerInvariantFailed(
                code,
                candidate_id=None if candidate is None else candidate.candidate_id,
                generation=None if candidate is None else candidate.generation,
            ),
        )
        raise SchedulerInvariantError(code)

    async def _publish_cancelled_request(
        self, run_id, trial_id, spec, lifecycle
    ) -> None:
        lifecycle.cancelled()
        completed_ns = self.publisher.monotonic_ns() - self.publisher.origin_ns
        result = RequestResult(
            spec,
            RequestOutcome.CANCELLED,
            spec.scheduled_offset_ns,
            spec.scheduled_offset_ns,
            None,
            completed_ns,
        )
        await self.publisher.publish(
            run_id,
            trial_id,
            RequestCancelled(spec.request_id, result),
        )

    async def _start_request(
        self, run_id, trial_id, spec, lifecycle=None, *, publish_result=True
    ):
        if lifecycle is None:
            lifecycle = RequestLifecycleDriver(spec.request_id, self.lifecycle_observer)
            lifecycle.prepare()
        lifecycle.scheduled()
        await self.publisher.publish(
            run_id, trial_id, RequestScheduled(spec.request_id, spec.source_request_id)
        )
        task = asyncio.create_task(
            self._execute(
                run_id, trial_id, spec, lifecycle, publish_result=publish_result
            )
        )
        task.add_done_callback(
            lambda item: lifecycle.close_unexpected(cancelled=item.cancelled())
        )
        return task

    def _make_spec(
        self,
        run_id,
        trial_id,
        request: RequestTemplate,
        request_input,
        session_id=None,
        turn_id=None,
        request_id=None,
    ) -> RequestSpec:
        return RequestSpec(
            run_id,
            trial_id,
            request_id or self.id_factory(),
            self.id_factory(),
            request.source_request_id,
            session_id,
            turn_id,
            request_input,
            request.max_output_tokens,
            self.publisher.monotonic_ns() - self.publisher.origin_ns,
            self.publisher.origin_ns,
        )

    async def _execute(
        self,
        run_id,
        trial_id,
        spec: RequestSpec,
        lifecycle: RequestLifecycleDriver,
        *,
        publish_result: bool = True,
    ) -> RequestResult:
        lifecycle.in_flight()
        started = self.publisher.monotonic_ns() - self.publisher.origin_ns
        try:
            await self.publisher.publish(run_id, trial_id, RequestStarted(spec.request_id))
        except BaseException:
            await self._publish_cancelled_request(
                run_id, trial_id, spec, lifecycle
            )
            raise
        observer = build_response_observer(
            self.publisher,
            run_id,
            trial_id,
            spec.request_id,
            on_streaming=lifecycle.streaming,
            plugins=self.response_observers,
        )
        try:
            try:
                result = await self.client.execute(spec, observer)
            except Exception as error:
                result = RequestResult(
                    spec,
                    RequestOutcome.CLIENT_ERROR,
                    0,
                    0,
                    None,
                    0,
                    error_code=type(error).__name__,
                    error_message=str(error),
                )
            await observer.finish()
        except asyncio.CancelledError:
            await observer.cancel()
            result = RequestResult(
                spec,
                RequestOutcome.CANCELLED,
                spec.scheduled_offset_ns,
                started,
                None,
                self.publisher.monotonic_ns() - self.publisher.origin_ns,
            )
            await self.publisher.publish(
                run_id, trial_id, RequestCancelled(spec.request_id, result)
            )
            raise
        except BaseException:
            await observer.cancel()
            await self._publish_cancelled_request(
                run_id, trial_id, spec, lifecycle
            )
            raise
        lifecycle.terminal(result.outcome)
        if publish_result:
            await self._publish_result(run_id, trial_id, result)
        return result

    async def _publish_result(
        self, run_id, trial_id, result: RequestResult, *, logical_terminal: bool = True
    ) -> None:
        payload = (
            RequestCompleted(result.spec.request_id, result, logical_terminal)
            if result.outcome is RequestOutcome.SUCCESS
            else RequestFailed(result.spec.request_id, result, logical_terminal)
        )
        await self.publisher.publish(run_id, trial_id, payload)
