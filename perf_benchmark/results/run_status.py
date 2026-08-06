from __future__ import annotations

import html
import sqlite3
from pathlib import Path


def _connect(database):
    return sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro", uri=True)


def validate_run_ids(database, run_ids: tuple[str, ...], *, include_interrupted: bool = False):
    if not run_ids:
        raise ValueError("at least one run ID is required")
    placeholders = ",".join("?" for _ in run_ids)
    with _connect(database) as connection:
        rows = connection.execute(
            f"SELECT run_id, status FROM runs WHERE run_id IN ({placeholders})", run_ids
        ).fetchall()
    statuses = dict(rows)
    missing = [run_id for run_id in run_ids if run_id not in statuses]
    if missing:
        raise KeyError(f"runs not found: {', '.join(missing)}")
    unsupported = [
        f"{run_id}={status}"
        for run_id, status in statuses.items()
        if status not in {"completed", "interrupted"}
    ]
    if unsupported:
        raise ValueError(
            "only completed or interrupted Runs can be exported: " + ", ".join(sorted(unsupported))
        )
    interrupted = [run_id for run_id in run_ids if statuses[run_id] == "interrupted"]
    if interrupted and not include_interrupted:
        raise ValueError(
            "Run is interrupted and excluded from formal reports; use --include-interrupted for audit export: "
            + ", ".join(interrupted)
        )
    if include_interrupted and len(run_ids) > 1 and interrupted:
        raise ValueError("interrupted Runs can only be exported individually for audit")
    return statuses


def run_ids_in_database_order(database, *, include_interrupted: bool = False):
    statuses = ("completed", "interrupted") if include_interrupted else ("completed",)
    placeholders = ",".join("?" for _ in statuses)
    with _connect(database) as connection:
        return tuple(
            row[0]
            for row in connection.execute(
                f"SELECT run_id FROM runs WHERE status IN ({placeholders}) ORDER BY rowid",
                statuses,
            )
        )


def audit_notice(run_ids, statuses) -> str:
    interrupted = [run_id for run_id in run_ids if statuses.get(run_id) == "interrupted"]
    if not interrupted:
        return ""
    return (
        '<p class="audit">AUDIT ONLY: interrupted experiment; results are incomplete and '
        "must not be used for performance conclusions. "
        f"Run: {html.escape(', '.join(interrupted))}</p>"
    )
