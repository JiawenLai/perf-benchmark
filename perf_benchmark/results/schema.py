from __future__ import annotations

import sqlite3


CURRENT_SCHEMA_VERSION = 1
SCHEMA_ID = "perf-benchmark-results-v1"

_CANONICAL_SCHEMA = f"""
CREATE TABLE schema_info (
  version INTEGER PRIMARY KEY,
  schema_id TEXT NOT NULL UNIQUE,
  applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO schema_info(version, schema_id) VALUES ({CURRENT_SCHEMA_VERSION}, '{SCHEMA_ID}');

CREATE TABLE runs (
  run_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  effective_config_json TEXT NOT NULL,
  manifest_json TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  error TEXT
);

CREATE TABLE trials (
  trial_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  status TEXT NOT NULL,
  workload_kind TEXT NOT NULL,
  workload_config_json TEXT NOT NULL,
  diagnostics_json TEXT,
  selection_manifest_json TEXT,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  error TEXT
);

CREATE TABLE logical_requests (
  request_id TEXT PRIMARY KEY,
  trial_id TEXT NOT NULL,
  phase TEXT NOT NULL,
  source_request_id TEXT NOT NULL,
  session_id TEXT,
  turn_id TEXT,
  outcome TEXT,
  terminal_reason TEXT,
  terminal_attempt_id TEXT,
  offered_ns INTEGER NOT NULL,
  completed_ns INTEGER,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  retry_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE request_results (
  attempt_id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL,
  trial_id TEXT NOT NULL,
  phase TEXT NOT NULL DEFAULT 'steady',
  source_request_id TEXT NOT NULL,
  session_id TEXT,
  turn_id TEXT,
  outcome TEXT NOT NULL,
  scheduled_ns INTEGER NOT NULL,
  started_ns INTEGER NOT NULL,
  first_output_ns INTEGER,
  completed_ns INTEGER NOT NULL,
  token_offsets_json TEXT NOT NULL,
  itl_ns_json TEXT NOT NULL DEFAULT '[]',
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  cached_tokens INTEGER,
  http_status INTEGER,
  error_code TEXT,
  error_message TEXT
);
CREATE INDEX idx_request_attempts_logical ON request_results(trial_id, request_id);

CREATE TABLE session_results (
  session_id TEXT PRIMARY KEY,
  trial_id TEXT NOT NULL,
  source_unit_id TEXT NOT NULL,
  outcome TEXT,
  started_ns INTEGER NOT NULL,
  completed_ns INTEGER,
  turns_completed INTEGER NOT NULL DEFAULT 0,
  error_code TEXT,
  turns_started INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE metric_samples (
  trial_id TEXT NOT NULL,
  request_id TEXT NOT NULL,
  metric TEXT NOT NULL,
  value REAL NOT NULL,
  formula_version TEXT NOT NULL
);
CREATE INDEX idx_metric_distribution ON metric_samples(trial_id, metric, value);

CREATE TABLE metric_points (
  trial_id TEXT NOT NULL,
  scope TEXT NOT NULL,
  scope_id TEXT NOT NULL DEFAULT '',
  window TEXT NOT NULL,
  metric TEXT NOT NULL,
  statistic TEXT NOT NULL,
  value REAL NOT NULL,
  unit TEXT NOT NULL,
  formula_version TEXT NOT NULL,
  PRIMARY KEY (trial_id, scope, scope_id, window, metric, statistic, formula_version)
);
CREATE INDEX idx_metric_points_trial_window
  ON metric_points(trial_id, window, metric, statistic);

CREATE TABLE result_outbox (
  outbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  delivered_at TEXT,
  UNIQUE(run_id, kind)
);
CREATE INDEX idx_result_outbox_pending ON result_outbox(status, outbox_id);

CREATE TABLE post_process_executions (
  execution_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  plugin_name TEXT NOT NULL,
  plugin_version TEXT NOT NULL,
  config_json TEXT NOT NULL,
  status TEXT NOT NULL,
  artifact_path TEXT,
  artifact_hash TEXT,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  error TEXT
);
CREATE INDEX idx_post_process_execution_run
  ON post_process_executions(run_id, started_at);
"""

def initialize_schema(connection: sqlite3.Connection) -> None:
    tables = _application_tables(connection)
    if not tables:
        connection.executescript(_CANONICAL_SCHEMA)
        connection.commit()
        return
    _verify_canonical_schema(connection, tables)


def _application_tables(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _verify_canonical_schema(connection: sqlite3.Connection, tables: set[str]) -> None:
    expected_columns = _canonical_columns()
    expected_tables = set(expected_columns)
    if tables != expected_tables:
        _incompatible(
            f"expected tables {sorted(expected_tables)!r}, found {sorted(tables)!r}"
        )
    try:
        identity_rows = connection.execute(
            "SELECT version, schema_id FROM schema_info"
        ).fetchall()
    except sqlite3.DatabaseError as error:
        raise RuntimeError(f"incompatible result database: {error}") from error
    if identity_rows != [(CURRENT_SCHEMA_VERSION, SCHEMA_ID)]:
        _incompatible(f"unknown schema identity {identity_rows!r}")
    for table, expected in expected_columns.items():
        actual = tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
        if actual != expected:
            _incompatible(f"table {table!r} has columns {actual!r}; expected {expected!r}")


def _canonical_columns() -> dict[str, tuple[str, ...]]:
    with sqlite3.connect(":memory:") as canonical:
        canonical.executescript(_CANONICAL_SCHEMA)
        return {
            table: tuple(row[1] for row in canonical.execute(f"PRAGMA table_info({table})"))
            for table in _application_tables(canonical)
        }


def _incompatible(detail: str) -> None:
    raise RuntimeError(
        "incompatible result database; historical schema upgrades are unsupported: " + detail
    )
