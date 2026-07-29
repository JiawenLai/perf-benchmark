from __future__ import annotations
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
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
