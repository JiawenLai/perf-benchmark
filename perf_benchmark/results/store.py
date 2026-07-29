from __future__ import annotations
import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION, ResultDatabase, canonical_json
from perf_benchmark.results.metric_points import load_summary_from_metric_points


@dataclass(frozen=True, slots=True)
class OutboxRecord:
    outbox_id: int
    run_id: str
    kind: str
    payload: dict[str, object]
    attempts: int


class SqliteResultStore:
    def __init__(self, database: str | Path | ResultDatabase) -> None:
        self.database = (
            database if isinstance(database, ResultDatabase) else ResultDatabase(database)
        )

    def enqueue_run_projection(
        self,
        run_id: str,
        outbox_kinds: tuple[str, ...],
        *,
        connection: sqlite3.Connection,
    ) -> None:
        if connection.execute(
            "SELECT COUNT(*) FROM trials WHERE run_id=? "
            "AND (status != 'completed' OR NOT EXISTS ("
            "SELECT 1 FROM metric_points WHERE metric_points.trial_id=trials.trial_id))",
            (run_id,),
        ).fetchone()[0]:
            raise RuntimeError("cannot project a run with incomplete trials")
        payload = _run_projection(connection, run_id)
        connection.executemany(
            "INSERT INTO result_outbox(run_id, kind, payload_json) "
            "VALUES (?, ?, ?) ON CONFLICT(run_id, kind) DO NOTHING",
            ((run_id, kind, canonical_json(payload)) for kind in outbox_kinds),
        )

    def pending_outbox(self, *, limit: int = 100) -> tuple[OutboxRecord, ...]:
        if limit <= 0:
            raise ValueError("outbox limit must be positive")
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT outbox_id, run_id, kind, payload_json, attempts "
                "FROM result_outbox WHERE status='pending' "
                "ORDER BY outbox_id LIMIT ?",
                (limit,),
            ).fetchall()
        return tuple(
            OutboxRecord(row[0], row[1], row[2], json.loads(row[3]), row[4]) for row in rows
        )

    def mark_outbox_delivered(self, record: OutboxRecord) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE result_outbox SET status='delivered', attempts=attempts+1, "
                "last_error=NULL, payload_json='{}', delivered_at=CURRENT_TIMESTAMP "
                "WHERE outbox_id=? AND status='pending'",
                (record.outbox_id,),
            )

    def mark_outbox_failed(self, record: OutboxRecord, error: BaseException) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE result_outbox SET attempts=attempts+1, last_error=? "
                "WHERE outbox_id=? AND status='pending'",
                (str(error), record.outbox_id),
            )

    def begin_post_process(
        self, run_id: str, kind: str, plugin_name: str, plugin_version: str, config: Mapping
    ) -> str:
        execution_id = uuid.uuid4().hex
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO post_process_executions("
                "execution_id, run_id, kind, plugin_name, plugin_version, config_json, status"
                ") VALUES (?, ?, ?, ?, ?, ?, 'running')",
                (
                    execution_id,
                    run_id,
                    kind,
                    plugin_name,
                    plugin_version,
                    canonical_json(dict(config)),
                ),
            )
        return execution_id

    def finish_post_process(
        self,
        execution_id: str,
        *,
        status: str,
        artifact_path: str | None = None,
        artifact_hash: str | None = None,
        error: str | None = None,
    ) -> None:
        if status not in {"completed", "failed"}:
            raise ValueError("post-process status must be completed or failed")
        with self.database.connect() as connection:
            current = connection.execute(
                "SELECT status FROM post_process_executions WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
            if current is None:
                raise ValueError(f"unknown post-process execution: {execution_id}")
            if current[0] != "running":
                raise RuntimeError(
                    f"post-process execution {execution_id} is already {current[0]}"
                )
            updated = connection.execute(
                "UPDATE post_process_executions SET status=?, artifact_path=?, artifact_hash=?, "
                "completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE execution_id=? AND status='running'",
                (status, artifact_path, artifact_hash, error, execution_id),
            )
            if updated.rowcount != 1:
                raise RuntimeError(
                    f"post-process execution {execution_id} did not finalize from running"
                )

def _run_projection(connection: sqlite3.Connection, run_id: str) -> dict[str, object]:
    run = connection.execute(
        "SELECT status, effective_config_json, manifest_json, started_at, completed_at "
        "FROM runs WHERE run_id=?",
        (run_id,),
    ).fetchone()
    if run is None:
        raise KeyError(f"unknown run {run_id!r}")
    target, dataset = (
        (effective_config := json.loads(run[1])).get("target", {}),
        effective_config.get("dataset", {}),
    )
    trials = connection.execute(
        "SELECT trial_id, status, workload_kind, workload_config_json, selection_manifest_json, "
        "started_at, completed_at FROM trials WHERE run_id=? ORDER BY trial_id",
        (run_id,),
    ).fetchall()
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "run": {
            "run_id": run_id,
            "status": run[0],
            "started_at": run[3],
            "completed_at": run[4],
        },
        "target": {key: target.get(key) for key in ("model", "protocol")},
        "dataset": {key: dataset.get(key) for key in ("format", "adapter", "builder")},
        "manifest": json.loads(run[2]),
        "trials": [
            {
                "trial_id": row[0],
                "status": row[1],
                "workload_kind": row[2],
                "workload_config": json.loads(row[3]),
                "selection": json.loads(row[4]) if row[4] else None,
                "summary": load_summary_from_metric_points(connection, row[0]),
                "started_at": row[5],
                "completed_at": row[6],
            }
            for row in trials
        ],
    }
