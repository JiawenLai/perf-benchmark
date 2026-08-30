from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter_ns
from typing import Any
from uuid import uuid4


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class Turn:
    request: dict[str, Any]
    id: str = field(default_factory=lambda: new_id("turn"))
    session_id: str | None = None
    response: dict[str, Any] | None = None
    status: str = "pending"
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    measurements: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def start(self) -> None:
        self.status = "running"
        self.started_at = now()
        self.measurements["started_ns"] = perf_counter_ns()

    def succeed(self, response: dict[str, Any]) -> None:
        self.response = response
        self.status = "succeeded"
        self.finished_at = now()
        self.measurements["completed_ns"] = perf_counter_ns()

    def fail(self, error: str) -> None:
        self.error = error
        self.status = "failed"
        self.finished_at = now()
        self.measurements["completed_ns"] = perf_counter_ns()

    def cancel(self, reason: str) -> None:
        self.error = reason
        self.status = "cancelled"
        self.finished_at = now()
        self.measurements["completed_ns"] = perf_counter_ns()

    def skip(self, reason: str) -> None:
        self.error = reason
        self.status = "skipped"
        self.finished_at = now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "request": self.request,
            "response": self.response,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "measurements": self.measurements,
            "metrics": self.metrics,
            "metadata": self.metadata,
        }


@dataclass(slots=True)
class Session:
    turns: list[Turn]
    id: str = field(default_factory=lambda: new_id("session"))
    trial_id: str | None = None
    status: str = "pending"
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    measurements: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def link(self) -> None:
        for turn in self.turns:
            turn.session_id = self.id

    def start(self) -> None:
        self.status = "running"
        self.started_at = now()
        self.measurements["started_ns"] = perf_counter_ns()

    def finish(self) -> None:
        cancelled = next((turn for turn in self.turns if turn.status == "cancelled"), None)
        failed = next((turn for turn in self.turns if turn.status == "failed"), None)
        skipped = next((turn for turn in self.turns if turn.status == "skipped"), None)
        self.status = "cancelled" if cancelled else "failed" if failed or skipped else "succeeded"
        terminal = cancelled or failed or skipped
        self.error = terminal.error if terminal else None
        self.finished_at = now()
        self.measurements["completed_ns"] = perf_counter_ns()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "trial_id": self.trial_id,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "measurements": self.measurements,
            "metrics": self.metrics,
            "metadata": self.metadata,
            "turns": [turn.to_dict() for turn in self.turns],
        }


@dataclass(slots=True)
class Trial:
    sessions: list[Session]
    id: str = field(default_factory=lambda: new_id("trial"))
    run_id: str | None = None
    status: str = "pending"
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    measurements: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def turns(self) -> list[Turn]:
        return [turn for session in self.sessions for turn in session.turns]

    def link(self) -> None:
        for session in self.sessions:
            session.trial_id = self.id
            session.link()

    def start(self) -> None:
        self.status = "running"
        self.started_at = now()
        self.measurements["started_ns"] = perf_counter_ns()

    def finish(self) -> None:
        cancelled = next((session for session in self.sessions if session.status == "cancelled"), None)
        failed = next((session for session in self.sessions if session.status == "failed"), None)
        self.status = "cancelled" if cancelled else "failed" if failed else "succeeded"
        terminal = cancelled or failed
        self.error = terminal.error if terminal else None
        self.finished_at = now()
        self.measurements["completed_ns"] = perf_counter_ns()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "measurements": self.measurements,
            "metrics": self.metrics,
            "metadata": self.metadata,
            "sessions": [session.to_dict() for session in self.sessions],
        }


@dataclass(slots=True)
class Run:
    name: str
    id: str = field(default_factory=lambda: new_id("run"))
    trials: list[Trial] = field(default_factory=list)
    raw_records: list[dict[str, Any]] = field(default_factory=list, repr=False)
    status: str = "pending"
    error: str | None = None
    created_at: str = field(default_factory=now)
    started_at: str | None = None
    finished_at: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    measurements: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def sessions(self) -> list[Session]:
        return [session for trial in self.trials for session in trial.sessions]

    @property
    def turns(self) -> list[Turn]:
        return [turn for trial in self.trials for turn in trial.turns]

    def link(self) -> None:
        for trial in self.trials:
            trial.run_id = self.id
            trial.link()

    def start(self) -> None:
        self.status = "running"
        self.started_at = now()
        self.measurements["started_ns"] = perf_counter_ns()

    def finish(self) -> None:
        cancelled = next((trial for trial in self.trials if trial.status == "cancelled"), None)
        failed = next((trial for trial in self.trials if trial.status == "failed"), None)
        self.status = "cancelled" if cancelled else "failed" if failed else "succeeded"
        terminal = cancelled or failed
        self.error = terminal.error if terminal else None
        self.finished_at = now()
        self.measurements["completed_ns"] = perf_counter_ns()

    def fail(self, error: str) -> None:
        self.status = "failed"
        self.error = error
        self.finished_at = now()
        self.measurements["completed_ns"] = perf_counter_ns()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status,
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "events": self.events,
            "measurements": self.measurements,
            "metrics": self.metrics,
            "artifacts": self.artifacts,
            "metadata": self.metadata,
            "trials": [trial.to_dict() for trial in self.trials],
        }
