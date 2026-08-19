from __future__ import annotations

import json
import sqlite3
from pathlib import Path

CURRENT_SCHEMA_VERSION = 12
SCHEMA_ID = "perf-benchmark-results-v12"
PROJECTION_CONTRACT_VERSION = "2"


class ResultDatabase:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and self.path.stat().st_size:
            with sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True) as connection:
                actual = _schema_signature(connection)
                if actual:
                    _verify_canonical_schema(connection, actual)
        with sqlite3.connect(self.path) as connection:
            initialize_schema(connection)
            _configure_connection(connection)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        _configure_connection(connection)
        return connection


def _configure_connection(connection: sqlite3.Connection) -> None:
    connection.executescript(
        "PRAGMA busy_timeout=30000; PRAGMA journal_mode=WAL; "
        "PRAGMA synchronous=NORMAL; PRAGMA temp_store=FILE;"
    )


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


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
  prepared_dataset_identity TEXT NOT NULL,
  route_facts_json TEXT NOT NULL,
  component_graph_hash TEXT NOT NULL,
  provenance_json TEXT NOT NULL,
  diagnostics_json TEXT NOT NULL,
  population_json TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  error TEXT
);

CREATE TABLE run_artifacts (
  run_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  identity TEXT NOT NULL,
  selected_ids_hash TEXT,
  PRIMARY KEY (run_id, kind, identity)
);

CREATE TABLE trials (
  trial_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  status TEXT NOT NULL,
  workload_kind TEXT NOT NULL,
  workload_config_json TEXT NOT NULL,
  projection_policy_json TEXT NOT NULL DEFAULT '{{}}',
  projection_contract_version TEXT NOT NULL DEFAULT '{PROJECTION_CONTRACT_VERSION}',
  projection_formula_version TEXT NOT NULL DEFAULT '1',
  measured_start_ns INTEGER,
  measured_end_ns INTEGER,
  steady_duration_ns INTEGER,
  diagnostics_json TEXT,
  selection_id TEXT NOT NULL,
  prepared_dataset_identity TEXT NOT NULL,
  prepared_workload_identity TEXT NOT NULL,
  selected_ids_hash TEXT NOT NULL,
  selection_policy_identity TEXT NOT NULL,
  selection_diagnostics_json TEXT NOT NULL,
  workload_view TEXT NOT NULL,
  context_mode TEXT NOT NULL,
  turn_shape TEXT NOT NULL,
  selection_policy_json TEXT NOT NULL,
  selection_demand_json TEXT NOT NULL,
  candidate_token_index_identity TEXT,
  population_json TEXT NOT NULL,
  input_condition_json TEXT NOT NULL,
  output_tokens INTEGER,
  eligible_count INTEGER NOT NULL,
  required_units INTEGER NOT NULL,
  allocation_hash TEXT NOT NULL,
  warmup_rank_start INTEGER,
  warmup_rank_count INTEGER NOT NULL,
  warmup_ids_hash TEXT,
  measured_rank_start INTEGER,
  measured_rank_count INTEGER NOT NULL,
  measured_ids_hash TEXT,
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
  error_message TEXT,
  cancellation_trigger TEXT,
  cancellation_chunk_threshold INTEGER,
  cancellation_time_threshold_ns INTEGER,
  cancellation_observed_chunks INTEGER,
  cancellation_elapsed_ns INTEGER,
  cancellation_propagation_mode TEXT,
  retry_of_attempt_id TEXT
);
CREATE INDEX idx_request_attempts_logical ON request_results(trial_id, request_id);

CREATE TABLE arrival_facts (
  event_id TEXT PRIMARY KEY,
  trial_id TEXT NOT NULL,
  phase TEXT NOT NULL,
  kind TEXT NOT NULL,
  due_offset_ns INTEGER NOT NULL,
  reason TEXT NOT NULL
);
CREATE INDEX idx_arrival_facts_trial_kind ON arrival_facts(trial_id, kind);

CREATE TABLE scheduling_facts (
  trial_id TEXT NOT NULL,
  execution TEXT NOT NULL,
  contract_version TEXT NOT NULL,
  policy_json TEXT NOT NULL,
  policy_hash TEXT,
  PRIMARY KEY (trial_id, execution)
);

CREATE TABLE session_results (
  session_id TEXT PRIMARY KEY,
  trial_id TEXT NOT NULL,
  phase TEXT NOT NULL DEFAULT 'steady',
  source_unit_id TEXT NOT NULL,
  outcome TEXT,
  started_ns INTEGER NOT NULL,
  completed_ns INTEGER,
  turns_completed INTEGER NOT NULL DEFAULT 0,
  error_code TEXT,
  turns_started INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE session_lifecycle_facts (
  event_id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  trial_id TEXT NOT NULL,
  phase TEXT NOT NULL,
  kind TEXT NOT NULL,
  turn_id TEXT,
  offset_ns INTEGER NOT NULL,
  detail_json TEXT NOT NULL
);
CREATE INDEX idx_session_lifecycle_trial ON session_lifecycle_facts(trial_id, offset_ns, event_id);

CREATE TABLE session_runtime_facts (
  trial_id TEXT PRIMARY KEY,
  trial_session_supply INTEGER NOT NULL,
  active_session_capacity INTEGER NOT NULL,
  supply_exhausted INTEGER NOT NULL,
  capacity_shortfall INTEGER NOT NULL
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
  value REAL,
  unit TEXT NOT NULL,
  formula_version TEXT NOT NULL,
  availability TEXT NOT NULL DEFAULT 'available',
  unavailable_reason TEXT,
  valid_sample_count INTEGER,
  expected_sample_count INTEGER,
  missing_sample_count INTEGER,
  PRIMARY KEY (trial_id, scope, scope_id, window, metric, statistic, formula_version)
);
CREATE INDEX idx_metric_points_trial_window
  ON metric_points(trial_id, window, metric, statistic);

CREATE TABLE trial_windows (
  trial_id TEXT NOT NULL,
  window TEXT NOT NULL,
  start_ns INTEGER,
  end_ns INTEGER,
  duration_ns INTEGER,
  available INTEGER NOT NULL,
  unavailable_reason TEXT,
  formula_version TEXT NOT NULL,
  PRIMARY KEY (trial_id, window, formula_version)
);
CREATE INDEX idx_trial_windows_trial ON trial_windows(trial_id, window);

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

-- Durable event identity ledger and bounded pending fact WAL.  The ledger is
-- retained for idempotency; WAL rows are removed atomically with fact writes.
CREATE TABLE fact_event_ids (
  event_id TEXT PRIMARY KEY,
  accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE fact_wal (
  event_id TEXT PRIMARY KEY,
  sequence INTEGER NOT NULL,
  payload BLOB NOT NULL,
  accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_fact_wal_sequence ON fact_wal(sequence, event_id);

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
    actual = _schema_signature(connection)
    if not actual:
        connection.executescript(_CANONICAL_SCHEMA)
        connection.commit()
        return
    _verify_canonical_schema(connection, actual)


def _verify_canonical_schema(
    connection: sqlite3.Connection, actual: tuple[tuple[object, ...], ...]
) -> None:
    expected = _canonical_signature()
    if actual != expected:
        _incompatible("database structure differs from the canonical schema")
    try:
        identity_rows = connection.execute("SELECT version, schema_id FROM schema_info").fetchall()
    except sqlite3.DatabaseError as error:
        raise RuntimeError(f"incompatible result database: {error}") from error
    if identity_rows != [(CURRENT_SCHEMA_VERSION, SCHEMA_ID)]:
        _incompatible(f"unknown schema identity {identity_rows!r}")


def _canonical_signature() -> tuple[tuple[object, ...], ...]:
    with sqlite3.connect(":memory:") as canonical:
        canonical.executescript(_CANONICAL_SCHEMA)
        return _schema_signature(canonical)


def _schema_signature(connection: sqlite3.Connection) -> tuple[tuple[object, ...], ...]:
    return tuple(
        tuple(row)
        for row in connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
    )


def _incompatible(detail: str) -> None:
    raise RuntimeError(
        "incompatible result database; historical schema upgrades are unsupported: " + detail
    )
