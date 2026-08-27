"""MySQL result sink owned by the mysql-result-sink Delivery Plugin."""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Mapping

if TYPE_CHECKING:
    from perf_benchmark.results.post_process import PostProcessExecution


@dataclass(frozen=True, slots=True)
class MySqlConnectionConfig:
    host: str
    port: int
    user: str
    password: str
    database: str
    connect_timeout_s: float = 5.0


def write_canonical_projection(cursor, payload: Mapping[str, object]) -> None:
    # Project the canonical run/trial view without introducing case identifiers.
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS benchmark_runs (
            run_id VARCHAR(128) PRIMARY KEY,
            status VARCHAR(32) NOT NULL,
            effective_config_json LONGTEXT NOT NULL,
            run_facts_json LONGTEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS benchmark_trials (
            trial_id VARCHAR(160) PRIMARY KEY,
            run_id VARCHAR(128) NOT NULL,
            status VARCHAR(32) NOT NULL,
            workload_kind VARCHAR(64) NOT NULL,
            workload_config_json LONGTEXT NOT NULL,
            selection_facts_json LONGTEXT NOT NULL,
            scheduling_facts_json LONGTEXT NOT NULL,
            summary_json LONGTEXT NOT NULL,
            diagnostics_json LONGTEXT NOT NULL,
            INDEX idx_benchmark_trials_run_id (run_id)
        )
        """
    )
    run = payload["run"]
    run_id = str(run["run_id"])
    cursor.execute(
        """
        INSERT INTO benchmark_runs(run_id, status, effective_config_json, run_facts_json)
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            status=VALUES(status), effective_config_json=VALUES(effective_config_json),
            run_facts_json=VALUES(run_facts_json)
        """,
        (
            run_id,
            str(run["status"]),
            _json(run["effective_config"]),
            _json(payload["run_facts"]),
        ),
    )
    for trial in payload["trials"]:
        trial_id = str(trial["trial_id"])
        cursor.execute(
            """
            INSERT INTO benchmark_trials(
                trial_id, run_id, status, workload_kind, workload_config_json,
                selection_facts_json, scheduling_facts_json,
                summary_json, diagnostics_json
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                status=VALUES(status), workload_kind=VALUES(workload_kind),
                workload_config_json=VALUES(workload_config_json),
                selection_facts_json=VALUES(selection_facts_json),
                scheduling_facts_json=VALUES(scheduling_facts_json),
                summary_json=VALUES(summary_json), diagnostics_json=VALUES(diagnostics_json)
            """,
            (
                trial_id,
                run_id,
                str(trial["status"]),
                str(trial["workload_kind"]),
                _json(trial["workload_config"]),
                _json(trial["selection"]),
                _json(trial["scheduling"]),
                _json(trial["summary"]),
                _json(trial["diagnostics"]),
            ),
        )


def write_post_process_execution(cursor, execution: PostProcessExecution) -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS benchmark_post_process_executions (
            execution_id VARCHAR(128) PRIMARY KEY,
            run_id VARCHAR(128) NOT NULL,
            kind VARCHAR(64) NOT NULL,
            plugin_name VARCHAR(128) NOT NULL,
            plugin_version VARCHAR(64) NOT NULL,
            config_json LONGTEXT NOT NULL,
            status VARCHAR(32) NOT NULL,
            artifact_path LONGTEXT,
            artifact_hash VARCHAR(128),
            started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP NULL,
            error LONGTEXT,
            INDEX idx_benchmark_post_process_run_id (run_id, started_at)
        )
        """
    )
    cursor.execute(
        """
        INSERT INTO benchmark_post_process_executions(
            execution_id, run_id, kind, plugin_name, plugin_version, config_json,
            status, completed_at
        ) VALUES (%s, %s, %s, %s, %s, %s, 'completed', CURRENT_TIMESTAMP)
        """,
        (
            execution.execution_id,
            execution.run_id,
            execution.kind,
            execution.plugin_name,
            execution.plugin_version,
            _json(dict(execution.config)),
        ),
    )


class MySqlResultSink:
    # Optional post-run sink for canonical run/trial and execution facts.

    def __init__(
        self, config: MySqlConnectionConfig, *, driver_loader: Callable[[], object] | None = None
    ) -> None:
        self.config, self.driver_loader = config, driver_loader or _load_driver

    def check_connection(self) -> None:
        connection = self._connect()
        try:
            cursor = connection.cursor()
            try:
                cursor.execute("SELECT 1")
            finally:
                cursor.close()
        finally:
            connection.close()

    def deliver(
        self, payload: Mapping[str, object], execution: PostProcessExecution
    ) -> None:
        connection = self._connect()
        try:
            cursor = connection.cursor()
            try:
                write_canonical_projection(cursor, payload)
                write_post_process_execution(cursor, execution)
                connection.commit()
            finally:
                cursor.close()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _connect(self):
        driver = self.driver_loader()
        try:
            return driver.connect(
                host=self.config.host,
                port=self.config.port,
                user=self.config.user,
                password=self.config.password,
                database=self.config.database,
                connect_timeout=self.config.connect_timeout_s,
                charset="utf8mb4",
                autocommit=False,
            )
        except Exception as error:
            raise RuntimeError(
                f"MySQL connection failed ({type(error).__name__})"
            ) from error


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _load_driver():
    return importlib.import_module("pymysql")


__all__ = [
    "MySqlConnectionConfig",
    "MySqlResultSink",
    "write_canonical_projection",
    "write_post_process_execution",
]
