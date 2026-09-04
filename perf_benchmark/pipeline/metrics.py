from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import asdict, fields
import logging

from perf_benchmark.core.models import (
    LifecycleMeasurements, RequestMeasurements, SessionMeasurements, TurnMeasurements,
    freeze_snapshot,
)
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter
from perf_benchmark.pipeline.context import MetricsContext
from perf_benchmark.pipeline.contracts.facts import TrialFact
from perf_benchmark.pipeline.contracts.metrics import MetricsBackend, MetricsPlugin, ResultPublisher
from perf_benchmark.pipeline.contracts.results import (
    ComputedAttemptResult, ComputedResultBatch, ComputedSessionResult, ComputedTurnResult,
)
from perf_benchmark.pipeline.measurement import AttemptFact, OccupancyFact, SessionFact, TurnFact

logger = logging.getLogger("perf_benchmark.metrics")


def _mutable(value):
    if isinstance(value, Mapping):
        return {key: _mutable(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_mutable(item) for item in value]
    return value


def _key(fact):
    if isinstance(fact, OccupancyFact):
        return None
    if isinstance(fact, AttemptFact):
        return "attempt", fact.id, fact.attempts
    return ("session" if isinstance(fact, SessionFact) else "turn"), fact.id, 0


_RESULT_FIELDS = {
    cls: tuple(f.name for f in fields(cls) if f.name not in {"metrics", "measurements", "metadata", "usage"})
    for cls in (ComputedTurnResult, ComputedSessionResult)
}


def _computed(fact, metrics):
    if isinstance(fact, SessionFact):
        return ComputedSessionResult(
            **{name: getattr(fact, name) for name in _RESULT_FIELDS[ComputedSessionResult]},
            measurements=SessionMeasurements(
                LifecycleMeasurements(fact.started_ns, fact.completed_ns),
                fact.target_ns, fact.offered_ns, fact.admitted_ns,
            ),
            metadata=_mutable(fact.metadata), metrics=metrics,
        )
    request = RequestMeasurements(
        attempts=fact.attempts, response_mode=fact.response_mode,
        target_ns=fact.target_ns, offered_ns=fact.offered_ns, admitted_ns=fact.admitted_ns,
        started_ns=fact.request_ns,
        first_output_ns=fact.first_ns, last_output_ns=fact.last_ns,
        response_completed_ns=fact.response_completed_ns, http_status=fact.http_status,
        output_event_count=fact.output_event_count, output_chars=fact.output_chars,
        finish_reason=fact.finish_reason, output_kind=fact.output_kind,
    )
    if isinstance(fact, AttemptFact):
        return ComputedAttemptResult(
            fact.id, fact.session_id, fact.attempts, fact.status, fact.error, fact.error_origin,
            request, dict(fact.usage), metrics, fact.scenario_passed, fact.trigger_ns,
            fact.decision_ns, fact.applied_ns, _mutable(fact.plan),
        )
    return ComputedTurnResult(
        **{name: getattr(fact, name) for name in _RESULT_FIELDS[ComputedTurnResult]},
        metadata=_mutable(fact.metadata), usage=dict(fact.usage),
        measurements=TurnMeasurements(
            LifecycleMeasurements(fact.turn_started_ns, fact.turn_completed_ns),
            request, fact.total_started_ns,
        ),
        metrics=metrics,
    )


class _MetricProcessor:
    def __init__(self, backend):
        self.backend = backend

    def open(self):
        self.backend.open()

    def close(self):
        self.backend.close()

    def write_batch(self, facts):
        expected = {_key(fact) for fact in facts if not isinstance(fact, OccupancyFact)}
        updates = {}
        for update in self.backend.consume(tuple(facts)):
            key = update.scope, update.id, update.attempt
            if key not in expected or key in updates:
                raise ValueError(f"unknown or duplicate metric result: {key}")
            if not isinstance(update.metrics, dict):
                raise TypeError("metric result must contain a metrics dictionary")
            updates[key] = update.metrics
        if updates.keys() != expected:
            raise ValueError(f"missing metric results: {expected - updates.keys()}")
        turns, sessions, attempts = [], [], []
        groups = {"turn": turns, "session": sessions, "attempt": attempts}
        for fact in facts:
            key = _key(fact)
            if key is not None:
                groups[key[0]].append(_computed(fact, updates[key]))
        return ComputedResultBatch(tuple(turns), tuple(sessions), tuple(attempts)) if expected else None


class MetricsRuntime:
    def __init__(
        self,
        backend: MetricsBackend,
        ctx: MetricsContext,
        publish_results: ResultPublisher,
    ) -> None:
        self.backend, self.ctx = backend, ctx
        self.writer = AsyncBatchWriter(
            _MetricProcessor(backend), publish=publish_results, on_error=ctx.cancellation.cancel,
        )
        self.active_trial = None

    @classmethod
    async def create(
        cls,
        plugin: MetricsPlugin,
        ctx: MetricsContext,
        *,
        publish_results: ResultPublisher,
    ):
        runtime = cls(plugin.create_backend(), ctx, publish_results)
        await runtime.writer.start()
        return runtime

    async def open_trial(self, trial):
        if self.active_trial is not None:
            raise RuntimeError("only one metrics Trial may be active")
        self.active_trial = trial.id
        return MetricsCollector(self, trial.id)

    async def finalize(self, run):
        if self.active_trial is not None:
            raise RuntimeError("cannot finalize metrics with an active Trial")
        return await self.writer.call(self.backend.finalize_run, run.id)

    async def close(self):
        await self.writer.close()


class MetricsCollector:
    def __init__(self, runtime, trial_id):
        self.runtime, self.trial_id = runtime, trial_id
        self.closed = self.finalized = False

    def _submit(self, fact):
        if self.closed or self.finalized:
            raise RuntimeError("metrics Trial is closed")
        self.runtime.writer.submit(fact)

    def _snapshot(self, turn, trace=None, result=None):
        request = result.request if result is not None else turn.measurements.request
        trace = result.trace if result is not None else trace
        if trace is not None and (trace.turn_id, trace.attempt) != (turn.id, request.attempts):
            raise ValueError("response trace belongs to another Turn or Attempt")
        extras = {}
        if result is not None:
            if (result.turn_id, result.attempt) != (turn.id, request.attempts):
                raise ValueError("result belongs to another Turn or Attempt")
            extras = {name: getattr(result, name) for name in (
                "error_origin", "trigger_ns", "decision_ns", "applied_ns",
            )}
            extras["plan"] = freeze_snapshot(asdict(result.plan) if result.plan else {})
        return (AttemptFact if result is not None else TurnFact)(
            trial_id=self.trial_id, id=turn.id, session_id=turn.session_id, ordinal=turn.ordinal,
            status=result.status if result is not None else turn.status,
            started_at=turn.started_at, finished_at=turn.finished_at,
            error=result.error if result is not None else turn.error,
            estimated_input_tokens=turn.estimated_input_tokens,
            reference_output_tokens=turn.reference_output_tokens,
            requested_output_tokens=turn.requested_output_tokens,
            usage=freeze_snapshot(result.usage if result is not None else turn.usage),
            metadata=freeze_snapshot(turn.metadata),
            response_samples=trace.samples if trace is not None else (),
            target_ns=request.target_ns, offered_ns=request.offered_ns,
            admitted_ns=request.admitted_ns,
            turn_started_ns=turn.measurements.lifecycle.started_ns,
            turn_completed_ns=(request.response_completed_ns if result is not None
                               else turn.measurements.lifecycle.completed_ns),
            attempts=request.attempts, response_mode=request.response_mode, request_ns=request.started_ns,
            first_ns=request.first_output_ns, last_ns=request.last_output_ns,
            response_completed_ns=request.response_completed_ns, http_status=request.http_status,
            output_event_count=request.output_event_count, output_chars=request.output_chars,
            finish_reason=request.finish_reason,
            scenario_passed=result.scenario_passed if result is not None else turn.scenario_passed,
            total_started_ns=turn.measurements.total_started_ns, output_kind=request.output_kind, **extras,
        )

    def record_turn(self, turn, trace=None):
        self._submit(self._snapshot(turn, trace))

    def record_attempt(self, turn, result):
        self._submit(self._snapshot(turn, result=result))

    def record_session(self, session):
        lifecycle = session.measurements.lifecycle
        if lifecycle.started_ns is None or lifecycle.completed_ns is None:
            raise RuntimeError("session lifecycle measurements are incomplete")
        self._submit(SessionFact(
            session.id, session.trial_id, session.ordinal, session.status, session.started_at,
            session.finished_at, session.error, freeze_snapshot(session.metadata), len(session.turns),
            session.measurements.target_ns, session.measurements.offered_ns,
            session.measurements.admitted_ns,
            lifecycle.started_ns, lifecycle.completed_ns,
            sum(turn.status == "succeeded" for turn in session.turns),
        ))

    def record_occupancy(self, kind, at_ns, value):
        self._submit(OccupancyFact(self.trial_id, kind, at_ns, value))

    async def finalize(self, trial, fact: TrialFact):
        if self.closed or self.finalized or trial.id != self.trial_id:
            raise ValueError("metrics collector finalized for a closed or different Trial")
        if fact.trial_id != trial.id or fact.status != trial.status:
            raise ValueError("TrialFact belongs to another Trial state")
        self.finalized = True
        report = await self.runtime.writer.call(self.runtime.backend.finalize_trial, fact)
        trial.measurements.metric_windows = report.windows
        trial.measurements.metric_counts = report.counts
        trial.measurements.diagnostics.update(report.diagnostics)
        logger.info(
            "stage=metrics event=metrics.calculated trial_id=%s status=%s points=%s",
            trial.id,
            trial.status,
            len(report.points),
        )
        return report.points

    async def close(self):
        if not self.closed:
            self.closed = True
            try:
                await self.runtime.writer.flush()
            finally:
                # Cleanup must run even when flush reports a failed consumer or publisher.
                loop = asyncio.get_running_loop()
                try:
                    await loop.run_in_executor(
                        self.runtime.writer.executor, self.runtime.backend.release_trial, self.trial_id,
                    )
                finally:
                    self.runtime.active_trial = None
