"""Transport-neutral commands and events for out-of-process Runtime Adapters."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class RuntimeCommandKind(StrEnum):
    START = "start"
    HEALTH = "health"
    EXECUTE = "execute"
    CANCEL = "cancel"
    STOP = "stop"


class RuntimeEventKind(StrEnum):
    READY = "ready"
    HEALTH = "health"
    STARTED = "started"
    DELTA = "delta"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXITED = "exited"


@dataclass(frozen=True, slots=True)
class RuntimeCommand:
    kind: RuntimeCommandKind
    run_id: str
    trial_id: str | None = None
    attempt_id: str | None = None
    payload: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "run_id": self.run_id,
            "trial_id": self.trial_id,
            "attempt_id": self.attempt_id,
            "payload": self.payload or {},
        }


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    kind: RuntimeEventKind
    run_id: str
    sequence: int
    trial_id: str | None = None
    attempt_id: str | None = None
    payload: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["kind"] = self.kind.value
        value["payload"] = self.payload or {}
        return value


def validate_runtime_event(event: RuntimeEvent) -> None:
    if not event.run_id:
        raise ValueError("Runtime event run_id must not be empty")
    if event.sequence < 0:
        raise ValueError("Runtime event sequence must not be negative")
    if event.kind is RuntimeEventKind.FAILED and not event.error_code:
        raise ValueError("failed Runtime events require error_code")

