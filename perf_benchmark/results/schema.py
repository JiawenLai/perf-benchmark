from __future__ import annotations

import sqlite3


MIGRATIONS = (
    """
    CREATE TABLE IF NOT EXISTS runs (
      run_id TEXT PRIMARY KEY,
      status TEXT NOT NULL,
      effective_config_json TEXT NOT NULL,
      manifest_json TEXT NOT NULL,
      started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      completed_at TEXT,
      error TEXT
    );
    CREATE TABLE IF NOT EXISTS trials (
      trial_id TEXT PRIMARY KEY,
      run_id TEXT NOT NULL,
      status TEXT NOT NULL,
      workload_kind TEXT NOT NULL,
      workload_config_json TEXT NOT NULL,
      summary_json TEXT,
      started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      completed_at TEXT,
      error TEXT
    );
    CREATE TABLE IF NOT EXISTS request_results (
      request_id TEXT PRIMARY KEY,
      attempt_id TEXT NOT NULL,
      trial_id TEXT NOT NULL,
      source_request_id TEXT NOT NULL,
      session_id TEXT,
      turn_id TEXT,
      outcome TEXT NOT NULL,
      scheduled_ns INTEGER NOT NULL,
      started_ns INTEGER NOT NULL,
      first_output_ns INTEGER,
      completed_ns INTEGER NOT NULL,
      token_offsets_json TEXT NOT NULL,
      prompt_tokens INTEGER,
      completion_tokens INTEGER,
      cached_tokens INTEGER,
      http_status INTEGER,
      error_code TEXT,
      error_message TEXT
    );
    CREATE TABLE IF NOT EXISTS metric_samples (
      trial_id TEXT NOT NULL,
      request_id TEXT NOT NULL,
      metric TEXT NOT NULL,
      value REAL NOT NULL,
      formula_version TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_metric_distribution
      ON metric_samples(trial_id, metric, value);
    """,
    """
    CREATE TABLE IF NOT EXISTS session_results (
      session_id TEXT PRIMARY KEY,
      trial_id TEXT NOT NULL,
      source_unit_id TEXT NOT NULL,
      outcome TEXT,
      started_ns INTEGER NOT NULL,
      completed_ns INTEGER,
      turns_completed INTEGER NOT NULL DEFAULT 0,
      error_code TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS post_process_results (
      run_id TEXT NOT NULL,
      kind TEXT NOT NULL,
      status TEXT NOT NULL,
      artifact_path TEXT,
      error TEXT,
      completed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(run_id, kind)
    );
    CREATE TABLE IF NOT EXISTS result_outbox (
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
    CREATE INDEX IF NOT EXISTS idx_result_outbox_pending
      ON result_outbox(status, outbox_id);
    """,
    """
    CREATE TABLE IF NOT EXISTS trials (
      trial_id TEXT PRIMARY KEY,
      run_id TEXT NOT NULL,
      status TEXT NOT NULL,
      workload_kind TEXT NOT NULL,
      workload_config_json TEXT NOT NULL,
      summary_json TEXT,
      started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      completed_at TEXT,
      error TEXT
    );
    ALTER TABLE trials ADD COLUMN diagnostics_json TEXT;
    """,
    """
    ALTER TABLE trials ADD COLUMN selection_manifest_json TEXT;
    """,
)

CURRENT_SCHEMA_VERSION = len(MIGRATIONS)


def initialize_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_info (
          version INTEGER PRIMARY KEY,
          applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    current = connection.execute(
        "SELECT COALESCE(MAX(version), 0) FROM schema_info"
    ).fetchone()[0]
    if current > CURRENT_SCHEMA_VERSION:
        raise RuntimeError(
            f"database uses newer schema version {current}; "
            f"supported version is {CURRENT_SCHEMA_VERSION}"
        )
    for version, script in enumerate(MIGRATIONS, start=1):
        if version <= current:
            continue
        connection.executescript(script)
        connection.execute(
            "INSERT INTO schema_info(version) VALUES (?)",
            (version,),
        )
        connection.commit()
