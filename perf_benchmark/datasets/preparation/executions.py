"""Durable execution journal for the Workload Preparation stage."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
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
    def __init__(
        self,
        preparation_execution_id: str,
        diagnostic_ref: str,
        *,
        stage: str,
    ) -> None:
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
    def __init__(
        self,
        preparation_execution_id: str,
        diagnostic_ref: str,
    ) -> None:
        self.preparation_execution_id = preparation_execution_id
        self.diagnostic_ref = diagnostic_ref
        self.code = "preparation_cancelled"
        self.stage = "workload_preparation"
        super().__init__(f"workload preparation cancelled; diagnostics={diagnostic_ref}")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS preparation_executions (
  execution_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  artifacts_json TEXT NOT NULL DEFAULT '[]',
  diagnostic_ref TEXT,
  error_type TEXT,
  error_code TEXT,
  error_stage TEXT,
  error_summary TEXT,
  profile_identity TEXT,
  cleanup_errors_json TEXT NOT NULL DEFAULT '[]'
);
"""

_SCHEMA_COLUMNS = (
    "execution_id", "status", "started_at", "completed_at", "artifacts_json",
    "diagnostic_ref", "error_type", "error_code", "error_stage", "error_summary",
    "profile_identity", "cleanup_errors_json",
)

_FACT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def _fact_name(value: object, fallback: str) -> str:
    text = str(value)
    return text if _FACT_NAME.fullmatch(text) else fallback


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cleanup_failure_fact(error: BaseException) -> dict[str, str]:
    error_type = _fact_name(type(error).__name__, "BaseException")
    return {
        "error_type": error_type,
        "summary": f"{error_type} (details redacted)",
    }


class PreparationExecutionStore:
    """Persist immutable preparation outcomes independently of benchmark results."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.executescript(_SCHEMA)
            columns = tuple(
                row[1]
                for row in connection.execute("PRAGMA table_info(preparation_executions)")
            )
        if columns != _SCHEMA_COLUMNS:
            raise RuntimeError("incompatible preparation execution database")

    def begin(self) -> PreparationExecutionRef:
        reference = PreparationExecutionRef(
            execution_id=uuid.uuid4().hex,
            status=PreparationExecutionStatus.RUNNING,
            started_at=_now(),
        )
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "INSERT INTO preparation_executions "
                "(execution_id, status, started_at) VALUES (?, ?, ?)",
                (reference.execution_id, reference.status.value, reference.started_at),
            )
        return reference

    def succeed(
        self,
        execution_id: str,
        *,
        artifacts: tuple[PreparationArtifactIdentity, ...],
    ) -> PreparationSuccessRef:
        completed_at = _now()
        artifacts_json = json.dumps(
            [{"kind": item.kind.value, "identity": item.identity} for item in artifacts],
            sort_keys=True,
            separators=(",", ":"),
        )
        self._guarded_update(
            "UPDATE preparation_executions "
            "SET status=?, completed_at=?, artifacts_json=? "
            "WHERE execution_id=? AND status=?",
            (
                PreparationExecutionStatus.SUCCEEDED.value,
                completed_at,
                artifacts_json,
                execution_id,
                PreparationExecutionStatus.RUNNING.value,
            ),
            "preparation execution is missing or already terminal",
        )
        return PreparationSuccessRef(execution_id, tuple(artifacts))

    def fail(
        self, execution_id: str, error: BaseException
    ) -> PreparationFailed | PreparationCancelled:
        diagnostic_ref = f"preparation-execution:{execution_id}"
        cancelled = isinstance(error, asyncio.CancelledError)
        if cancelled:
            status = PreparationExecutionStatus.CANCELLED
            error_code = "preparation_cancelled"
            error_stage = "workload_preparation"
            error_summary = redacted_error(error)
            profile_identity = None
        elif isinstance(error, BenchmarkError):
            status = PreparationExecutionStatus.FAILED
            error_code = _fact_name(
                error.code,
                "dataset_preparation_error",
            )
            error_stage = _fact_name(
                error.stage,
                "workload_preparation",
            )
            if isinstance(error, ProfilePreparationError):
                error_summary = str(error.context["summary"])
                profile_identity = str(error.context["profile_identity"])
            else:
                error_summary = redacted_error(error)
                profile_identity = None
        else:
            status = PreparationExecutionStatus.FAILED
            error_code = "unexpected_preparation_error"
            error_stage = "workload_preparation"
            error_summary = redacted_error(error)
            profile_identity = None
        error_type = _fact_name(type(error).__name__, "BaseException")
        cleanup_errors = tuple(
            _cleanup_failure_fact(value)
            for value in getattr(error, "cleanup_failures", ())
            if isinstance(value, BaseException)
        )
        self._guarded_update(
            "UPDATE preparation_executions "
            "SET status=?, completed_at=?, diagnostic_ref=?, error_type=?, "
            "error_code=?, error_stage=?, error_summary=?, profile_identity=?, "
            "cleanup_errors_json=? "
            "WHERE execution_id=? AND status=?",
            (
                status.value,
                _now(),
                diagnostic_ref,
                error_type,
                error_code,
                error_stage,
                error_summary,
                profile_identity,
                json.dumps(cleanup_errors, sort_keys=True, separators=(",", ":")),
                execution_id,
                PreparationExecutionStatus.RUNNING.value,
            ),
            "preparation execution is missing or already terminal",
        )
        if cancelled:
            return PreparationCancelled(execution_id, diagnostic_ref)
        return PreparationFailed(
            execution_id,
            diagnostic_ref,
            stage=error_stage,
        )

    def record_cleanup_failure(
        self,
        execution_id: str,
        error: BaseException,
        *,
        primary_error: BaseException | None = None,
    ) -> None:
        fact = _cleanup_failure_fact(error)
        current = self.get(execution_id)
        cleanup_errors = (*current.cleanup_errors, fact)
        self._guarded_update(
            "UPDATE preparation_executions "
            "SET cleanup_errors_json=? "
            "WHERE execution_id=? AND status<>?",
            (
                json.dumps(cleanup_errors, sort_keys=True, separators=(",", ":")),
                execution_id,
                PreparationExecutionStatus.RUNNING.value,
            ),
            "preparation execution is missing or not terminal",
        )
        if primary_error is not None and (add_note := getattr(primary_error, "add_note", None)):
            add_note(
                "preparation cleanup failed; diagnostics="
                f"preparation-execution:{execution_id}"
            )

    def get(self, execution_id: str) -> PreparationExecutionRef:
        with sqlite3.connect(self.path) as connection:
            row = connection.execute(
                "SELECT status, started_at, completed_at, artifacts_json, diagnostic_ref, "
                "error_type, error_code, error_stage, error_summary, profile_identity, "
                "cleanup_errors_json "
                "FROM preparation_executions WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
        if row is None:
            raise KeyError(execution_id)
        artifacts = tuple(PreparationArtifactIdentity(**item) for item in json.loads(row[3]))
        return PreparationExecutionRef(
            execution_id=execution_id,
            status=PreparationExecutionStatus(row[0]),
            started_at=row[1],
            completed_at=row[2],
            artifacts=artifacts,
            diagnostic_ref=row[4],
            error_type=row[5],
            error_code=row[6],
            error_stage=row[7],
            error_summary=row[8],
            profile_identity=row[9],
            cleanup_errors=tuple(json.loads(row[10])),
        )

    def all(self) -> tuple[PreparationExecutionRef, ...]:
        with sqlite3.connect(self.path) as connection:
            execution_ids = tuple(
                row[0]
                for row in connection.execute(
                    "SELECT execution_id FROM preparation_executions "
                    "ORDER BY started_at, execution_id"
                )
            )
        return tuple(self.get(execution_id) for execution_id in execution_ids)

    def _guarded_update(
        self,
        statement: str,
        parameters: tuple[object, ...],
        invalid_transition: str,
    ) -> None:
        with sqlite3.connect(self.path) as connection:
            cursor = connection.execute(statement, parameters)
            if cursor.rowcount != 1:
                raise RuntimeError(invalid_transition)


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
