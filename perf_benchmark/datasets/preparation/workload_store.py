from __future__ import annotations

import sqlite3
from pathlib import Path


STAGING_SCHEMA = """
CREATE TABLE normalized_requests (
    row_id INTEGER PRIMARY KEY,
    source_ref TEXT NOT NULL,
    source_request_id TEXT NOT NULL,
    user_key TEXT,
    conversation_key TEXT,
    created_ns INTEGER,
    completed_ns INTEGER,
    stable_sequence INTEGER NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    request_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL
);
"""

PREPARED_SCHEMA = """
CREATE TABLE dataset_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    manifest_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE workload_units (
    source_rank INTEGER NOT NULL,
    unit_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    group_key TEXT,
    user_key TEXT,
    historical_start_ns INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    turn_count INTEGER NOT NULL DEFAULT 0,
    request_json TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE workload_turns (
    unit_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    turn_id TEXT NOT NULL,
    source_request_id TEXT NOT NULL,
    created_ns INTEGER,
    completed_ns INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    request_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (unit_id, ordinal),
    UNIQUE (unit_id, turn_id)
);
CREATE TABLE dataset_issues (
    code TEXT NOT NULL,
    severity TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX idx_units_history
    ON workload_units(historical_start_ns, unit_id);
CREATE INDEX idx_units_source_rank
    ON workload_units(source_rank, unit_id);
CREATE INDEX idx_turn_lookup
    ON workload_turns(unit_id, ordinal);
"""


def connect(path: str | Path, *, read_only: bool = False) -> sqlite3.Connection:
    if read_only:
        uri = f"file:{Path(path).resolve()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
    else:
        connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_staging(connection: sqlite3.Connection, memory_budget_mb: int) -> None:
    _configure_build(connection, memory_budget_mb)
    connection.executescript(STAGING_SCHEMA)


def initialize_prepared(connection: sqlite3.Connection, memory_budget_mb: int) -> None:
    _configure_build(connection, memory_budget_mb)
    connection.executescript(PREPARED_SCHEMA)


def create_staging_indexes(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE INDEX idx_stage_conversation
          ON normalized_requests(conversation_key, created_ns, stable_sequence, source_request_id);
        CREATE INDEX idx_stage_user
          ON normalized_requests(user_key, created_ns, stable_sequence, source_request_id);
        """
    )


def _configure_build(connection: sqlite3.Connection, memory_budget_mb: int) -> None:
    cache_kib = max(2_048, memory_budget_mb * 1024 // 16)
    # Build databases are private temporary artifacts until workload publication
    # commits and atomically publishes them. A rollback journal only duplicates
    # the large request payloads without making a partial build observable.
    connection.execute("PRAGMA page_size=8192")
    connection.execute("PRAGMA journal_mode=OFF")
    connection.execute("PRAGMA synchronous=OFF")
    connection.execute("PRAGMA locking_mode=EXCLUSIVE")
    connection.execute("PRAGMA temp_store=FILE")
    connection.execute(f"PRAGMA cache_size=-{cache_kib}")
