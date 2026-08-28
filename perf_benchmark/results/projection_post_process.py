"""Audited post-processing attempts bound to immutable Result Projections."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from perf_benchmark.results.result_projection import (
    ResultProjectionRef,
    validate_result_projection,
)
from perf_benchmark.core.diagnostics import redacted_error, sanitize_persisted


_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ProjectionPostProcessExecution:
    execution_id: str
    projection_id: str
    kind: str
    implementation_identity: str
    config_json: str


class ProjectionPostProcessor:
    def __init__(self, database: str | os.PathLike[str]) -> None:
        self.database = Path(database).resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.database) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS post_process_executions (
                  execution_id TEXT PRIMARY KEY, projection_id TEXT NOT NULL,
                  kind TEXT NOT NULL, implementation_identity TEXT NOT NULL,
                  config_json TEXT NOT NULL, status TEXT NOT NULL,
                  artifact_identity TEXT, diagnostic TEXT,
                  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                  completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS delivery_outbox (
                  projection_id TEXT NOT NULL, kind TEXT NOT NULL,
                  payload_hash TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                  PRIMARY KEY(projection_id, kind, payload_hash)
                );
                """
            )

    def execute(
        self,
        projection: ResultProjectionRef,
        *,
        kind: str,
        implementation_identity: str,
        config: Mapping[str, object],
        operation: Callable[[ResultProjectionRef], str | os.PathLike[str] | None],
    ) -> ProjectionPostProcessExecution:
        validate_result_projection(projection)
        return self._execute(
            projection,
            kind=kind,
            implementation_identity=implementation_identity,
            config=config,
            operation=operation,
        )

    def _execute(
        self,
        projection: ResultProjectionRef,
        *,
        kind: str,
        implementation_identity: str,
        config: Mapping[str, object],
        operation: Callable[[ResultProjectionRef], str | os.PathLike[str] | None],
    ) -> ProjectionPostProcessExecution:
        # Scope is derived from the immutable Projection metadata rather than
        # accepted from plugin configuration.  This keeps post-process audit
        # records attributable even when a plugin supplies a misleading value.
        scope_kind = _projection_scope_kind(projection)
        persisted_config = sanitize_persisted(config)
        if not isinstance(persisted_config, dict):
            raise TypeError("post-process configuration must sanitize to an object")
        persisted_config["scope"] = {
            "kind": scope_kind,
            "id": projection.scope_id,
        }
        config_json = json.dumps(
            persisted_config, sort_keys=True, separators=(",", ":"), default=str
        )
        execution = ProjectionPostProcessExecution(
            uuid.uuid4().hex,
            projection.projection_id,
            kind,
            implementation_identity,
            config_json,
        )
        _LOG.info(
            "projection_post_process_begin projection_id=%s kind=%s implementation=%s",
            projection.projection_id,
            kind,
            implementation_identity,
        )
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "INSERT INTO post_process_executions VALUES (?, ?, ?, ?, ?, 'running', "
                "NULL, NULL, CURRENT_TIMESTAMP, NULL)",
                (
                    execution.execution_id,
                    execution.projection_id,
                    kind,
                    implementation_identity,
                    config_json,
                ),
            )
        try:
            artifact = operation(projection)
            artifact_identity = _artifact_identity(artifact)
        except BaseException as error:
            _finish(self.database, execution.execution_id, "failed", None, redacted_error(error))
            _LOG.error(
                "projection_post_process_failed projection_id=%s kind=%s error_type=%s",
                projection.projection_id,
                kind,
                type(error).__name__,
            )
            raise
        _finish(self.database, execution.execution_id, "succeeded", artifact_identity, None)
        _LOG.info(
            "projection_post_process_complete projection_id=%s kind=%s artifact=%s",
            projection.projection_id,
            kind,
            artifact_identity is not None,
        )
        return execution

    def enqueue_delivery(
        self, projection: ResultProjectionRef, kind: str, payload: Mapping[str, object]
    ) -> str:
        validate_result_projection(projection)
        return self._enqueue_delivery(projection, kind, payload)

    def _enqueue_delivery(
        self, projection: ResultProjectionRef, kind: str, payload: Mapping[str, object]
    ) -> str:
        payload_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "INSERT OR IGNORE INTO delivery_outbox VALUES (?, ?, ?, 'pending')",
                (projection.projection_id, kind, payload_hash),
            )
        return payload_hash

    def execute_delivery(
        self,
        projection: ResultProjectionRef,
        *,
        kind: str,
        implementation_identity: str,
        config: Mapping[str, object],
        payload: Mapping[str, object],
        operation: Callable[[ResultProjectionRef], str | os.PathLike[str] | None],
    ) -> ProjectionPostProcessExecution:
        validate_result_projection(projection)
        payload_hash = self._enqueue_delivery(projection, kind, payload)
        try:
            execution = self._execute(
                projection,
                kind=kind,
                implementation_identity=implementation_identity,
                config=config,
                operation=operation,
            )
        except BaseException:
            self._finish_delivery(projection, kind, payload_hash, "failed")
            raise
        self._finish_delivery(projection, kind, payload_hash, "delivered")
        return execution

    def _finish_delivery(
        self, projection: ResultProjectionRef, kind: str, payload_hash: str, status: str
    ) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "UPDATE delivery_outbox SET status = ? WHERE projection_id = ? "
                "AND kind = ? AND payload_hash = ?",
                (status, projection.projection_id, kind, payload_hash),
            )


def _artifact_identity(artifact) -> str | None:
    if artifact is None:
        return None
    path = Path(artifact)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _projection_scope_kind(projection: ResultProjectionRef) -> str:
    """Read the scope from the already validated immutable artifact."""

    with sqlite3.connect(f"{projection.location.as_uri()}?mode=ro", uri=True) as connection:
        row = connection.execute(
            "SELECT scope, scope_id FROM projection_metadata"
        ).fetchone()
    if row is None or row[1] != projection.scope_id or row[0] not in {"run", "trial"}:
        raise ValueError("Result Projection scope metadata is invalid")
    return str(row[0])


def _finish(database, execution_id, status, artifact_identity, diagnostic) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE post_process_executions SET status = ?, artifact_identity = ?, "
            "diagnostic = ?, completed_at = CURRENT_TIMESTAMP WHERE execution_id = ?",
            (status, artifact_identity, diagnostic, execution_id),
        )


__all__ = ["ProjectionPostProcessExecution", "ProjectionPostProcessor"]
