from __future__ import annotations

import sqlite3

from perf_benchmark.core.models import MetricName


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
      token_offsets_json TEXT NOT NULL, -- deprecated process-only field; new writes are []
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
    """
    CREATE TABLE IF NOT EXISTS request_results (
      request_id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL, trial_id TEXT NOT NULL,
      source_request_id TEXT NOT NULL, session_id TEXT, turn_id TEXT, outcome TEXT NOT NULL,
      scheduled_ns INTEGER NOT NULL, started_ns INTEGER NOT NULL, first_output_ns INTEGER,
      completed_ns INTEGER NOT NULL, token_offsets_json TEXT NOT NULL, prompt_tokens INTEGER,
      completion_tokens INTEGER, cached_tokens INTEGER, http_status INTEGER,
      error_code TEXT, error_message TEXT
    );
    ALTER TABLE request_results ADD COLUMN phase TEXT NOT NULL DEFAULT 'steady';
    """,
    """
    ALTER TABLE session_results ADD COLUMN turns_started INTEGER NOT NULL DEFAULT 0;
    """,
    f"""
    CREATE TABLE IF NOT EXISTS metric_samples (
      trial_id TEXT NOT NULL,
      request_id TEXT NOT NULL,
      metric TEXT NOT NULL,
      value REAL NOT NULL,
      formula_version TEXT NOT NULL
    );
    ALTER TABLE request_results ADD COLUMN itl_ns_json TEXT NOT NULL DEFAULT '[]';
    UPDATE request_results
    SET itl_ns_json = COALESCE((
      SELECT json_group_array(CAST(value * 1000000 AS INTEGER))
      FROM metric_samples
      WHERE metric = '{MetricName.ITL_MS.value}'
        AND metric_samples.request_id = request_results.request_id
    ), '[]');
    DELETE FROM metric_samples WHERE metric = '{MetricName.ITL_MS.value}';
    UPDATE request_results SET token_offsets_json = '[]';
    """,
    """
    CREATE TABLE IF NOT EXISTS metric_points (
      trial_id TEXT NOT NULL,
      scope TEXT NOT NULL,
      scope_id TEXT NOT NULL DEFAULT '',
      window TEXT NOT NULL,
      metric TEXT NOT NULL,
      statistic TEXT NOT NULL,
      value REAL NOT NULL,
      unit TEXT NOT NULL,
      formula_version TEXT NOT NULL,
      PRIMARY KEY (
        trial_id, scope, scope_id, window, metric, statistic, formula_version
      )
    );
    CREATE INDEX IF NOT EXISTS idx_metric_points_trial_window
      ON metric_points(trial_id, window, metric, statistic);
    ALTER TABLE trials DROP COLUMN summary_json;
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
    current = connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_info").fetchone()[0]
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
