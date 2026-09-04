"""Common bounded Saver runtime.

Saver Plugins provide only a synchronous storage backend.  This Host owns
snapshotting, queue capacity, batching, the single writer thread, flushing and
failure propagation.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import fields, is_dataclass
from itertools import islice
from types import MappingProxyType

from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.pipeline.contracts.facts import TrialFact
from perf_benchmark.pipeline.contracts.results import ComputedResultBatch, MetricPoint
from perf_benchmark.pipeline.contracts.saver import (
    AttemptResultRecord,
    MeasurementRecord,
    MetricWindowResultRecord,
    RunRecord,
    SaverBackend,
    SaverPlugin,
    SessionResultRecord,
    TrialFactRecord,
    TrialResultRecord,
    TurnResultRecord,
)


def _freeze(value):
    if is_dataclass(value):
        return MappingProxyType(
            {item.name: _freeze(getattr(value, item.name)) for item in fields(value)}
        )
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _run_record(run: Run) -> RunRecord:
    return RunRecord(
        run.id,
        run.name,
        run.status,
        run.created_at,
        run.preparing_at,
        run.started_at,
        run.finished_at,
        run.error,
        _freeze(run.counts),
    )


def _trial_records(trial: Trial, fact: TrialFact | None):
    if trial.run_id is None:
        raise ValueError("cannot persist a Trial before it is registered with a Run")
    yield TrialResultRecord(
        trial.id,
        trial.run_id,
        trial.name,
        trial.ordinal,
        trial.status,
        _freeze(trial.parameters),
        _freeze(trial.metadata),
        trial.started_at,
        trial.finished_at,
        trial.error,
        trial.session_count,
        trial.turn_count,
        trial.succeeded_turns,
        trial.failed_turns + trial.cancelled_turns,
    )
    yield MeasurementRecord(
        trial.run_id, "trial", trial.id, "lifecycle", _freeze(trial.measurements.lifecycle)
    )
    yield MeasurementRecord(
        trial.run_id,
        "trial",
        trial.id,
        "metric_counts",
        _freeze(trial.measurements.metric_counts),
    )
    yield MeasurementRecord(
        trial.run_id,
        "trial",
        trial.id,
        "diagnostics",
        _freeze(trial.measurements.diagnostics),
    )
    yield from (
        MetricWindowResultRecord(
            trial.run_id,
            "trial",
            trial.id,
            item.window,
            item.start_ns,
            item.end_ns,
            item.duration_s,
            item.availability,
            item.unavailable_reason,
        )
        for item in trial.measurements.metric_windows
    )
    if fact is not None:
        if fact.trial_id != trial.id or fact.status != trial.status:
            raise ValueError("TrialFact belongs to another Trial state")
        yield TrialFactRecord(fact)


def _session_record(session) -> SessionResultRecord:
    return SessionResultRecord(
        session.id,
        session.trial_id,
        session.ordinal,
        session.status,
        session.started_at,
        session.finished_at,
        session.error,
        _freeze(session.metadata),
        _freeze(session.measurements),
        _freeze(session.metrics),
        len(session.turns) if isinstance(session, Session) else session.turn_count,
    )


def _turn_record(turn) -> TurnResultRecord:
    return TurnResultRecord(
        turn.id,
        turn.session_id,
        turn.ordinal,
        turn.status,
        turn.started_at,
        turn.finished_at,
        turn.error,
        turn.estimated_input_tokens,
        turn.reference_output_tokens,
        turn.requested_output_tokens,
        _freeze(turn.usage),
        _freeze(turn.measurements),
        _freeze(turn.metrics),
        _freeze(turn.metadata),
        turn.scenario_passed,
    )


def _attempt_record(attempt) -> AttemptResultRecord:
    return AttemptResultRecord(
        attempt.turn_id,
        attempt.session_id,
        attempt.attempt,
        attempt.status,
        attempt.error,
        attempt.error_origin,
        _freeze(attempt.measurements),
        _freeze(attempt.usage),
        _freeze(attempt.metrics),
        attempt.scenario_passed,
        attempt.trigger_ns,
        attempt.decision_ns,
        attempt.applied_ns,
        _freeze(attempt.plan),
    )


class SaverRuntime:
    def __init__(self, backend: SaverBackend, run: Run, ctx: SaverContext) -> None:
        self.backend = backend
        self.run = run
        self.ctx = ctx
        self.writer = AsyncBatchWriter(backend, on_error=ctx.cancellation.cancel)

    @classmethod
    async def create(cls, plugin: SaverPlugin, run: Run, ctx: SaverContext):
        runtime = cls(plugin.create_backend(_run_record(run), ctx), run, ctx)
        await runtime.writer.start()
        artifact = runtime.backend.artifact
        run.artifacts[artifact.kind] = artifact.location
        return runtime

    @property
    def artifact(self):
        return self.backend.artifact

    async def write_results(self, batch: ComputedResultBatch) -> None:
        self.writer.submit_many(
            tuple(_turn_record(turn) for turn in batch.turns)
            + tuple(_session_record(session) for session in batch.sessions)
            + tuple(_attempt_record(attempt) for attempt in batch.attempts)
        )

    async def write_session(self, session: Session) -> None:
        self.writer.submit(_session_record(session))

    async def write_trial(self, trial: Trial, fact: TrialFact | None = None) -> None:
        self.writer.submit_many(tuple(_trial_records(trial, fact)))

    async def write_metric_points(self, points: Collection[MetricPoint]) -> None:
        source = iter(points)
        while batch := tuple(islice(source, 100)):
            self.writer.submit_many(batch)
            await self.writer.flush()

    async def flush(self) -> None:
        await self.writer.flush()

    async def finalize(self, run: Run):
        self.writer.submit(
            MeasurementRecord(
                run.id, "run", run.id, "lifecycle", _freeze(run.measurements.lifecycle)
            )
        )
        return await self.writer.call(self.backend.finalize, _run_record(run))

    async def close(self) -> None:
        await self.writer.close()


__all__ = ["SaverRuntime"]
