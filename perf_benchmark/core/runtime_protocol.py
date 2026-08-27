from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Mapping


PROTOCOL_VERSION = 1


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
            "protocol_version": PROTOCOL_VERSION,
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
        value["protocol_version"] = PROTOCOL_VERSION
        value["kind"] = self.kind.value
        value["payload"] = self.payload or {}
        return value


def _require_mapping(data: object, label: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise TypeError(f"{label} must be a mapping")
    return data


def _protocol_version(data: Mapping[str, Any]) -> int:
    if "protocol_version" not in data:
        return PROTOCOL_VERSION
    version = data["protocol_version"]
    if not isinstance(version, int) or isinstance(version, bool):
        raise ValueError("protocol_version must be an int")
    if version != PROTOCOL_VERSION:
        raise ValueError(f"unsupported protocol_version: {version}")
    return version


def validate_runtime_command(command: RuntimeCommand) -> None:
    if not command.run_id:
        raise ValueError("Runtime command run_id must not be empty")
    if command.kind is RuntimeCommandKind.EXECUTE and not command.attempt_id:
        raise ValueError("execute Runtime commands require attempt_id")
    if command.kind is RuntimeCommandKind.CANCEL and not command.attempt_id:
        raise ValueError("cancel Runtime commands require attempt_id")


def validate_runtime_event(event: RuntimeEvent) -> None:
    if not event.run_id:
        raise ValueError("Runtime event run_id must not be empty")
    if event.sequence < 0:
        raise ValueError("Runtime event sequence must not be negative")
    if event.kind is RuntimeEventKind.FAILED and not event.error_code:
        raise ValueError("failed Runtime events require error_code")


def parse_runtime_command(data: object) -> RuntimeCommand:
    payload = _require_mapping(data, "Runtime command")
    _protocol_version(payload)
    try:
        kind = RuntimeCommandKind(payload["kind"])
    except KeyError as error:
        raise ValueError("Runtime command kind is required") from error
    except ValueError as error:
        raise ValueError(f"unknown Runtime command kind: {payload.get('kind')!r}") from error
    run_id = payload.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("Runtime command run_id must be a non-empty string")
    command = RuntimeCommand(
        kind,
        run_id,
        trial_id=payload.get("trial_id"),
        attempt_id=payload.get("attempt_id"),
        payload=dict(payload.get("payload") or {}),
    )
    validate_runtime_command(command)
    return command


def parse_runtime_event(data: object) -> RuntimeEvent:
    payload = _require_mapping(data, "Runtime event")
    _protocol_version(payload)
    try:
        kind = RuntimeEventKind(payload["kind"])
    except KeyError as error:
        raise ValueError("Runtime event kind is required") from error
    except ValueError as error:
        raise ValueError(f"unknown Runtime event kind: {payload.get('kind')!r}") from error
    run_id = payload.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("Runtime event run_id must be a non-empty string")
    sequence = payload.get("sequence")
    if not isinstance(sequence, int) or isinstance(sequence, bool):
        raise ValueError("Runtime event sequence must be an int")
    event = RuntimeEvent(
        kind,
        run_id,
        sequence,
        trial_id=payload.get("trial_id"),
        attempt_id=payload.get("attempt_id"),
        payload=dict(payload.get("payload") or {}),
        error_code=payload.get("error_code"),
        error_message=payload.get("error_message"),
    )
    validate_runtime_event(event)
    return event
