from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from perf_benchmark.core.diagnostics import redacted_error
from perf_benchmark.core.errors import (
    BenchmarkError,
    DatasetPreparationError,
    ProfilePreparationError,
)


class PreparationExecutionStatus(str, Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PreparationArtifactKind(str, Enum):
    PREPARED_DATASET = "prepared-dataset"
    SELECTION = "selection"


@dataclass(frozen=True, slots=True)
class PreparationArtifactIdentity:
    kind: PreparationArtifactKind
    identity: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", PreparationArtifactKind(self.kind))
        if not self.identity:
            raise ValueError("preparation artifact identity must not be empty")


@dataclass(frozen=True, slots=True)
class PreparationExecutionRef:
    execution_id: str
    status: PreparationExecutionStatus
    started_at: str
    completed_at: str | None = None
    artifacts: tuple[PreparationArtifactIdentity, ...] = ()
    diagnostic_ref: str | None = None
    error_type: str | None = None
    error_code: str | None = None
    error_stage: str | None = None
    error_summary: str | None = None
    profile_identity: str | None = None
    cleanup_errors: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class PreparationSuccessRef:
    execution_id: str
    artifacts: tuple[PreparationArtifactIdentity, ...]


class PreparationFailed(DatasetPreparationError):
    def __init__(self, preparation_execution_id: str, diagnostic_ref: str, *, stage: str):
        self.preparation_execution_id = preparation_execution_id
        self.diagnostic_ref = diagnostic_ref
        super().__init__(
            f"workload preparation failed; diagnostics={diagnostic_ref}",
            code="workload_preparation_failed",
            stage=stage,
            context={
                "preparation_execution_id": preparation_execution_id,
                "diagnostic_ref": diagnostic_ref,
            },
        )


class PreparationCancelled(asyncio.CancelledError):
    def __init__(self, preparation_execution_id: str, diagnostic_ref: str):
        self.preparation_execution_id = preparation_execution_id
        self.diagnostic_ref = diagnostic_ref
        self.code = "preparation_cancelled"
        self.stage = "workload_preparation"
        super().__init__(f"workload preparation cancelled; diagnostics={diagnostic_ref}")


_FACT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def _fact_name(value: object, fallback: str) -> str:
    text = str(value)
    return text if _FACT_NAME.fullmatch(text) else fallback


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cleanup_failure_fact(error: BaseException) -> dict[str, str]:
    error_type = _fact_name(type(error).__name__, "BaseException")
    return {"error_type": error_type, "summary": f"{error_type} (details redacted)"}


class PreparationExecutionStore:
    """Atomic low-volume JSON facts for workload preparation executions."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        if self.path.exists() and not self.path.is_dir():
            raise RuntimeError("incompatible preparation execution store")
        self.path.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def begin(self) -> PreparationExecutionRef:
        reference = PreparationExecutionRef(
            execution_id=uuid.uuid4().hex,
            status=PreparationExecutionStatus.RUNNING,
            started_at=_now(),
        )
        with self._lock:
            self._write(reference, create=True)
        return reference

    def succeed(
        self, execution_id: str, *, artifacts: tuple[PreparationArtifactIdentity, ...]
    ) -> PreparationSuccessRef:
        with self._lock:
            current = self.get(execution_id)
            if current.status is not PreparationExecutionStatus.RUNNING:
                raise RuntimeError("preparation execution is missing or already terminal")
            self._write(
                PreparationExecutionRef(
                    execution_id=current.execution_id,
                    status=PreparationExecutionStatus.SUCCEEDED,
                    started_at=current.started_at,
                    completed_at=_now(),
                    artifacts=tuple(artifacts),
                )
            )
        return PreparationSuccessRef(execution_id, tuple(artifacts))

    def fail(
        self, execution_id: str, error: BaseException
    ) -> PreparationFailed | PreparationCancelled:
        diagnostic_ref = f"preparation-execution:{execution_id}"
        cancelled = isinstance(error, asyncio.CancelledError)
        status = (
            PreparationExecutionStatus.CANCELLED
            if cancelled
            else PreparationExecutionStatus.FAILED
        )
        if cancelled:
            error_code, error_stage = "preparation_cancelled", "workload_preparation"
            error_summary, profile_identity = redacted_error(error), None
        elif isinstance(error, BenchmarkError):
            error_code = _fact_name(error.code, "dataset_preparation_error")
            error_stage = _fact_name(error.stage, "workload_preparation")
            if isinstance(error, ProfilePreparationError):
                error_summary = str(error.context["summary"])
                profile_identity = str(error.context["profile_identity"])
            else:
                error_summary, profile_identity = redacted_error(error), None
        else:
            error_code, error_stage = "unexpected_preparation_error", "workload_preparation"
            error_summary, profile_identity = redacted_error(error), None
        cleanup_errors = tuple(
            _cleanup_failure_fact(value)
            for value in getattr(error, "cleanup_failures", ())
            if isinstance(value, BaseException)
        )
        with self._lock:
            current = self.get(execution_id)
            if current.status is not PreparationExecutionStatus.RUNNING:
                raise RuntimeError("preparation execution is missing or already terminal")
            self._write(
                PreparationExecutionRef(
                    execution_id=current.execution_id,
                    status=status,
                    started_at=current.started_at,
                    completed_at=_now(),
                    diagnostic_ref=diagnostic_ref,
                    error_type=_fact_name(type(error).__name__, "BaseException"),
                    error_code=error_code,
                    error_stage=error_stage,
                    error_summary=error_summary,
                    profile_identity=profile_identity,
                    cleanup_errors=cleanup_errors,
                )
            )
        if cancelled:
            return PreparationCancelled(execution_id, diagnostic_ref)
        return PreparationFailed(execution_id, diagnostic_ref, stage=error_stage)

    def record_cleanup_failure(
        self,
        execution_id: str,
        error: BaseException,
        *,
        primary_error: BaseException | None = None,
    ) -> None:
        with self._lock:
            current = self.get(execution_id)
            if current.status is PreparationExecutionStatus.RUNNING:
                raise RuntimeError("preparation execution is missing or not terminal")
            value = asdict(current)
            value["cleanup_errors"] = (*current.cleanup_errors, _cleanup_failure_fact(error))
            self._write(_reference(value))
        if primary_error is not None and (add_note := getattr(primary_error, "add_note", None)):
            add_note(
                "preparation cleanup failed; diagnostics="
                f"preparation-execution:{execution_id}"
            )

    def get(self, execution_id: str) -> PreparationExecutionRef:
        target = self.path / f"{execution_id}.json"
        if not target.is_file():
            raise KeyError(execution_id)
        try:
            value = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise RuntimeError("incompatible preparation execution state") from error
        return _reference(value)

    def all(self) -> tuple[PreparationExecutionRef, ...]:
        references = tuple(self.get(path.stem) for path in self.path.glob("*.json"))
        return tuple(sorted(references, key=lambda item: (item.started_at, item.execution_id)))

    def _write(self, reference: PreparationExecutionRef, *, create: bool = False) -> None:
        target = self.path / f"{reference.execution_id}.json"
        if create and target.exists():
            raise RuntimeError("preparation execution already exists")
        descriptor, name = tempfile.mkstemp(
            prefix=f".{reference.execution_id}.", suffix=".json", dir=self.path
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(_json_value(reference), stream, sort_keys=True, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, target)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise


def _json_value(reference: PreparationExecutionRef) -> dict[str, object]:
    value = asdict(reference)
    value["status"] = reference.status.value
    value["artifacts"] = [
        {"kind": item.kind.value, "identity": item.identity} for item in reference.artifacts
    ]
    return value


def _reference(value: dict[str, object]) -> PreparationExecutionRef:
    try:
        status = value["status"]
        return PreparationExecutionRef(
            execution_id=str(value["execution_id"]),
            status=(
                status
                if isinstance(status, PreparationExecutionStatus)
                else PreparationExecutionStatus(str(status))
            ),
            started_at=str(value["started_at"]),
            completed_at=value.get("completed_at"),
            artifacts=tuple(
                PreparationArtifactIdentity(**item) for item in value.get("artifacts", ())
            ),
            diagnostic_ref=value.get("diagnostic_ref"),
            error_type=value.get("error_type"),
            error_code=value.get("error_code"),
            error_stage=value.get("error_stage"),
            error_summary=value.get("error_summary"),
            profile_identity=value.get("profile_identity"),
            cleanup_errors=tuple(value.get("cleanup_errors", ())),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("incompatible preparation execution state") from error


__all__ = [
    "PreparationArtifactKind",
    "PreparationArtifactIdentity",
    "PreparationCancelled",
    "PreparationExecutionRef",
    "PreparationExecutionStatus",
    "PreparationExecutionStore",
    "PreparationFailed",
    "PreparationSuccessRef",
]
