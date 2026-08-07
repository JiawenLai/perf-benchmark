"""Payload-free lifecycle facts for Workload Preparation attempts."""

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

from perf_benchmark.core.errors import BenchmarkError, DatasetPreparationError


class PreparationExecutionStatus(str, Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class PreparationArtifactIdentity:
    kind: str
    identity: str

    def __post_init__(self) -> None:
        if not self.kind or not self.identity:
            raise ValueError("preparation artifact kind and identity must not be empty")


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
    cleanup_error_type: str | None = None
    cleanup_error_code: str | None = None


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
        cause: BaseException,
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
            cause=cause,
        )


class PreparationCancelled(asyncio.CancelledError):
    def __init__(
        self,
        preparation_execution_id: str,
        diagnostic_ref: str,
        *,
        cause: BaseException,
    ) -> None:
        self.preparation_execution_id = preparation_execution_id
        self.diagnostic_ref = diagnostic_ref
        self.code = "preparation_cancelled"
        self.stage = "workload_preparation"
        super().__init__(f"workload preparation cancelled; diagnostics={diagnostic_ref}")
        self.__cause__ = cause


class _PreparationValueFailed(PreparationFailed, ValueError):
    pass


class _PreparationRuntimeFailed(PreparationFailed, RuntimeError):
    pass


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
  cleanup_error_type TEXT,
  cleanup_error_code TEXT
);
"""

_FACT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def _fact_name(value: object, fallback: str) -> str:
    text = str(value)
    return text if _FACT_NAME.fullmatch(text) else fallback


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PreparationExecutionStore:
    """Persist immutable preparation outcomes independently of benchmark results."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.executescript(_SCHEMA)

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
            [{"kind": item.kind, "identity": item.identity} for item in artifacts],
            sort_keys=True,
            separators=(",", ":"),
        )
        with sqlite3.connect(self.path) as connection:
            cursor = connection.execute(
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
            )
            if cursor.rowcount != 1:
                raise RuntimeError("preparation execution is missing or already terminal")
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
        elif isinstance(error, BenchmarkError):
            status = PreparationExecutionStatus.FAILED
            error_code = _fact_name(error.code, "dataset_preparation_error")
            error_stage = _fact_name(error.stage, "workload_preparation")
        else:
            status = PreparationExecutionStatus.FAILED
            error_code = "unexpected_preparation_error"
            error_stage = "workload_preparation"
        error_type = _fact_name(type(error).__name__, "BaseException")
        with sqlite3.connect(self.path) as connection:
            cursor = connection.execute(
                "UPDATE preparation_executions "
                "SET status=?, completed_at=?, diagnostic_ref=?, error_type=?, "
                "error_code=?, error_stage=? "
                "WHERE execution_id=? AND status=?",
                (
                    status.value,
                    _now(),
                    diagnostic_ref,
                    error_type,
                    error_code,
                    error_stage,
                    execution_id,
                    PreparationExecutionStatus.RUNNING.value,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("preparation execution is missing or already terminal")
        if cancelled:
            return PreparationCancelled(execution_id, diagnostic_ref, cause=error)
        failure_type = (
            _PreparationValueFailed
            if isinstance(error, ValueError)
            else _PreparationRuntimeFailed
            if isinstance(error, RuntimeError)
            else PreparationFailed
        )
        return failure_type(
            execution_id,
            diagnostic_ref,
            stage=error_stage,
            cause=error,
        )

    def record_cleanup_failure(
        self,
        execution_id: str,
        error: BaseException,
        *,
        primary_error: BaseException | None = None,
    ) -> None:
        error_type = _fact_name(type(error).__name__, "BaseException")
        with sqlite3.connect(self.path) as connection:
            cursor = connection.execute(
                "UPDATE preparation_executions "
                "SET cleanup_error_type=?, cleanup_error_code=? "
                "WHERE execution_id=? AND status<>?",
                (
                    error_type,
                    "preparation_cleanup_failed",
                    execution_id,
                    PreparationExecutionStatus.RUNNING.value,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("preparation execution is missing or not terminal")
        if primary_error is not None and (add_note := getattr(primary_error, "add_note", None)):
            add_note(
                "preparation cleanup failed; diagnostics="
                f"preparation-execution:{execution_id}"
            )

    def get(self, execution_id: str) -> PreparationExecutionRef:
        with sqlite3.connect(self.path) as connection:
            row = connection.execute(
                "SELECT status, started_at, completed_at, artifacts_json, diagnostic_ref, "
                "error_type, error_code, error_stage, cleanup_error_type, cleanup_error_code "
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
            cleanup_error_type=row[8],
            cleanup_error_code=row[9],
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


__all__ = [
    "PreparationArtifactIdentity",
    "PreparationCancelled",
    "PreparationExecutionRef",
    "PreparationExecutionStatus",
    "PreparationExecutionStore",
    "PreparationFailed",
    "PreparationSuccessRef",
]
