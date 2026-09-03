from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping

RUN_STARTED = "run.started"
RUN_PREPARING = "run.preparing"
RUN_BEFORE_START = "run.before_start"
RUN_COMPLETED = "run.completed"
RUN_FAILED = "run.failed"
RUN_CANCELLED = "run.cancelled"
EXECUTOR_BOUND = "executor.bound"
RUNTIME_CREATED = "runtime.created"
RUNTIME_PREPARE_STARTED = "runtime.prepare.started"
RUNTIME_PREPARE_COMPLETED = "runtime.prepare.completed"
RUNTIME_PREPARE_FAILED = "runtime.prepare.failed"
RUNTIME_CLOSE_STARTED = "runtime.close.started"
RUNTIME_CLOSE_COMPLETED = "runtime.close.completed"
RUNTIME_CLOSE_FAILED = "runtime.close.failed"
LOADER_BATCH_LOADED = "loader.batch.loaded"
LOADER_RECORD_INVALID = "loader.record.invalid"
NORMALIZATION_BATCH_COMPLETED = "normalization.batch.completed"
NORMALIZATION_RECORD_FAILED = "normalization.record.failed"
SELECTOR_BATCH_COMPLETED = "selector.batch.completed"
SELECTOR_COMPLETED = "selector.completed"
SCHEDULER_QUEUE_CHANGED = "scheduler.queue.changed"
SCHEDULER_CONCURRENCY_CHANGED = "scheduler.concurrency.changed"
SCHEDULER_WORKER_STARTED = "scheduler.worker.started"
SCHEDULER_WORKER_STOPPED = "scheduler.worker.stopped"
TRIAL_STARTED = "trial.started"
TRIAL_BEFORE_START = "trial.before_start"
TRIAL_COMPLETED = "trial.completed"
SESSION_STARTED = "session.started"
SESSION_BEFORE_START = "session.before_start"
SESSION_COMPLETED = "session.completed"
TURN_STARTED = "turn.started"
TURN_BEFORE_EXECUTE = "turn.before_execute"
TURN_COMPLETED = "turn.completed"
TURN_FAILED = "turn.failed"
TURN_CANCELLED = "turn.cancelled"
TURN_ATTEMPT_STARTED = "turn.attempt.started"
TURN_ATTEMPT_COMPLETED = "turn.attempt.completed"
TURN_ATTEMPT_CANCELLED = "turn.attempt.cancelled"
TURN_ATTEMPT_FAILED = "turn.attempt.failed"
REQUEST_BEFORE_SEND = "request.before_send"
REQUEST_QUEUED = "request.queued"
REQUEST_STARTED = "request.started"
REQUEST_FIRST_OUTPUT = "request.first_output"
REQUEST_COMPLETED = "request.completed"
REQUEST_FAILED = "request.failed"
REQUEST_CANCELLED = "request.cancelled"
USAGE_RECEIVED = "usage.received"
METRICS_CALCULATED = "metrics.calculated"
METRICS_UNAVAILABLE = "metrics.unavailable"
SAVER_TRANSACTION_STARTED = "saver.transaction.started"
SAVER_TRANSACTION_COMMITTED = "saver.transaction.committed"
SAVER_TRANSACTION_ROLLED_BACK = "saver.transaction.rolled_back"
SAVER_ARTIFACT_CREATED = "saver.artifact.created"
EXPORTER_OUTPUT_COMPLETED = "exporter.output.completed"
HANDLER_FAILED = "handler.failed"

EVENT_NAMES = frozenset(
    value for name, value in tuple(globals().items()) if name.isupper() and isinstance(value, str)
)

INTERCEPTOR_EVENTS = frozenset(
    {
        RUN_BEFORE_START,
        TRIAL_BEFORE_START,
        SESSION_BEFORE_START,
        TURN_BEFORE_EXECUTE,
        REQUEST_BEFORE_SEND,
    }
)

INTERCEPTOR_FIELDS = MappingProxyType(
    {
        RUN_BEFORE_START: frozenset({"name", "metadata"}),
        TRIAL_BEFORE_START: frozenset({"name", "metadata"}),
        SESSION_BEFORE_START: frozenset({"metadata"}),
        TURN_BEFORE_EXECUTE: frozenset({"metadata"}),
        REQUEST_BEFORE_SEND: frozenset({"url", "headers", "parameters"}),
    }
)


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


__all__ = [
    "EXECUTOR_BOUND",
    "EVENT_NAMES",
    "EXPORTER_OUTPUT_COMPLETED",
    "HANDLER_FAILED",
    "INTERCEPTOR_EVENTS",
    "INTERCEPTOR_FIELDS",
    "LOADER_BATCH_LOADED",
    "LOADER_RECORD_INVALID",
    "METRICS_CALCULATED",
    "METRICS_UNAVAILABLE",
    "NORMALIZATION_BATCH_COMPLETED",
    "NORMALIZATION_RECORD_FAILED",
    "REQUEST_BEFORE_SEND",
    "REQUEST_CANCELLED",
    "REQUEST_COMPLETED",
    "REQUEST_FAILED",
    "REQUEST_FIRST_OUTPUT",
    "REQUEST_QUEUED",
    "REQUEST_STARTED",
    "RUNTIME_CLOSE_COMPLETED",
    "RUNTIME_CLOSE_FAILED",
    "RUNTIME_CLOSE_STARTED",
    "RUNTIME_CREATED",
    "RUNTIME_PREPARE_COMPLETED",
    "RUNTIME_PREPARE_FAILED",
    "RUNTIME_PREPARE_STARTED",
    "RUN_BEFORE_START",
    "RUN_CANCELLED",
    "RUN_COMPLETED",
    "RUN_FAILED",
    "RUN_PREPARING",
    "RUN_STARTED",
    "SAVER_ARTIFACT_CREATED",
    "SAVER_TRANSACTION_COMMITTED",
    "SAVER_TRANSACTION_ROLLED_BACK",
    "SAVER_TRANSACTION_STARTED",
    "SCHEDULER_CONCURRENCY_CHANGED",
    "SCHEDULER_QUEUE_CHANGED",
    "SCHEDULER_WORKER_STARTED",
    "SCHEDULER_WORKER_STOPPED",
    "SELECTOR_BATCH_COMPLETED",
    "SELECTOR_COMPLETED",
    "SESSION_BEFORE_START",
    "SESSION_COMPLETED",
    "SESSION_STARTED",
    "TRIAL_BEFORE_START",
    "TRIAL_COMPLETED",
    "TRIAL_STARTED",
    "TURN_ATTEMPT_CANCELLED",
    "TURN_ATTEMPT_COMPLETED",
    "TURN_ATTEMPT_FAILED",
    "TURN_ATTEMPT_STARTED",
    "TURN_BEFORE_EXECUTE",
    "TURN_CANCELLED",
    "TURN_COMPLETED",
    "TURN_FAILED",
    "TURN_STARTED",
    "USAGE_RECEIVED",
    "LifecycleEvent",
    "utc_now",
]
