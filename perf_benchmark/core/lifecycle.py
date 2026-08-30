from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping

RUN_STARTED = "run.started"
RUN_COMPLETED = "run.completed"
RUN_FAILED = "run.failed"
RUN_CANCELLED = "run.cancelled"
EXECUTOR_BOUND = "executor.bound"
RUNTIME_CREATED = "runtime.created"
RUNTIME_PREPARE_BEFORE = "runtime.prepare.before"
RUNTIME_PREPARE_STARTED = "runtime.prepare.started"
RUNTIME_PREPARE_COMPLETED = "runtime.prepare.completed"
RUNTIME_PREPARE_FAILED = "runtime.prepare.failed"
RUNTIME_CLOSE_BEFORE = "runtime.close.before"
RUNTIME_CLOSED = "runtime.closed"
LOADER_RECORD_LOADED = "loader.record.loaded"
LOADER_RECORD_INVALID = "loader.record.invalid"
NORMALIZATION_RECORD_COMPLETED = "normalization.record.completed"
NORMALIZATION_RECORD_FAILED = "normalization.record.failed"
SELECTOR_SAMPLE_ACCEPTED = "selector.sample.accepted"
SELECTOR_SAMPLE_REJECTED = "selector.sample.rejected"
SELECTOR_COMPLETED = "selector.completed"
SCHEDULER_QUEUE_CHANGED = "scheduler.queue.changed"
SCHEDULER_CONCURRENCY_CHANGED = "scheduler.concurrency.changed"
SCHEDULER_WORKER_STARTED = "scheduler.worker.started"
SCHEDULER_WORKER_STOPPED = "scheduler.worker.stopped"
TRIAL_STARTED = "trial.started"
TRIAL_COMPLETED = "trial.completed"
SESSION_STARTED = "session.started"
SESSION_COMPLETED = "session.completed"
TURN_STARTED = "turn.started"
TURN_COMPLETED = "turn.completed"
TURN_FAILED = "turn.failed"
TURN_CANCELLED = "turn.cancelled"
TURN_ATTEMPT_STARTED = "turn.attempt.started"
TURN_ATTEMPT_COMPLETED = "turn.attempt.completed"
TURN_ATTEMPT_FAILED = "turn.attempt.failed"
REQUEST_BEFORE_SEND = "request.before_send"
REQUEST_QUEUED = "request.queued"
REQUEST_STARTED = "request.started"
REQUEST_FIRST_OUTPUT = "request.first_output"
REQUEST_COMPLETED = "request.completed"
REQUEST_FAILED = "request.failed"
REQUEST_CANCELLED = "request.cancelled"
STREAM_CHUNK_RECEIVED = "stream.chunk.received"
USAGE_RECEIVED = "usage.received"
METRICS_CALCULATED = "metrics.calculated"
METRICS_UNAVAILABLE = "metrics.unavailable"
SAVER_TRANSACTION_STARTED = "saver.transaction.started"
SAVER_TRANSACTION_COMMITTED = "saver.transaction.committed"
SAVER_TRANSACTION_ROLLED_BACK = "saver.transaction.rolled_back"
SAVER_ARTIFACT_CREATED = "saver.artifact.created"
EXPORTER_OUTPUT_COMPLETED = "exporter.output.completed"
HANDLER_FAILED = "handler.failed"

INTERCEPTOR_EVENTS = frozenset({
    RUNTIME_PREPARE_BEFORE,
    RUNTIME_CLOSE_BEFORE,
    REQUEST_BEFORE_SEND,
})


@dataclass(frozen=True, slots=True)
class LifecycleEvent:
    name: str
    at: str
    at_ns: int
    run_id: str
    stage: str | None = None
    trial_id: str | None = None
    session_id: str | None = None
    turn_id: str | None = None
    attempt: int | None = None
    data: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "at": self.at,
            "at_ns": self.at_ns,
            "run_id": self.run_id,
            "stage": self.stage,
            "trial_id": self.trial_id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "attempt": self.attempt,
            "data": dict(self.data),
        }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


__all__ = [name for name in globals() if name.isupper()] + ["LifecycleEvent", "utc_now"]
