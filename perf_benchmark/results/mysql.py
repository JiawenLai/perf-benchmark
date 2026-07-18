from __future__ import annotations

import importlib
import json
from dataclasses import dataclass
from typing import Callable, Mapping


@dataclass(frozen=True, slots=True)
class MySqlConnectionConfig:
    host: str
    port: int
    user: str
    password: str
    database: str
    connect_timeout_s: float = 5.0


class MySqlResultSink:
    def __init__(
        self,
        config: MySqlConnectionConfig,
        *,
        driver_loader: Callable[[], object] | None = None,
    ) -> None:
        self.config = config
        self.driver_loader = driver_loader or _load_driver

    def deliver(self, payload: Mapping[str, object]) -> None:
        driver = self.driver_loader()
        connection = driver.connect(
            host=self.config.host,
            port=self.config.port,
            user=self.config.user,
            password=self.config.password,
            database=self.config.database,
            connect_timeout=self.config.connect_timeout_s,
            charset="utf8mb4",
            autocommit=False,
        )
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(_CREATE_RUNS)
                cursor.execute(_CREATE_TRIALS)
                self._write_projection(cursor, payload)
                connection.commit()
            finally:
                cursor.close()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _write_projection(cursor, payload: Mapping[str, object]) -> None:
        run = payload["run"]
        target = payload["target"]
        dataset = payload["dataset"]
        cursor.execute(
            _UPSERT_RUN,
            (
                run["run_id"],
                payload["schema_version"],
                run["status"],
                target.get("model"),
                target.get("protocol"),
                _json(dataset),
                _json(payload["manifest"]),
                run.get("started_at"),
                run.get("completed_at"),
            ),
        )
        for trial in payload["trials"]:
            cursor.execute(
                _UPSERT_TRIAL,
                (
                    run["run_id"],
                    trial["trial_id"],
                    trial["status"],
                    trial["workload_kind"],
                    _json(trial["workload_config"]),
                    _json(trial["summary"]),
                    trial.get("started_at"),
                    trial.get("completed_at"),
                ),
            )


def _load_driver():
    return importlib.import_module("pymysql")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


_CREATE_RUNS = """
CREATE TABLE IF NOT EXISTS perf_benchmark_runs (
  run_id VARCHAR(255) PRIMARY KEY,
  projection_schema_version INT NOT NULL,
  status VARCHAR(32) NOT NULL,
  target_model VARCHAR(255),
  target_protocol VARCHAR(64),
  dataset_json JSON NOT NULL,
  manifest_json JSON NOT NULL,
  started_at DATETIME,
  completed_at DATETIME,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_CREATE_TRIALS = """
CREATE TABLE IF NOT EXISTS perf_benchmark_trials (
  run_id VARCHAR(255) NOT NULL,
  trial_id VARCHAR(255) NOT NULL,
  status VARCHAR(32) NOT NULL,
  workload_kind VARCHAR(64) NOT NULL,
  workload_config_json JSON NOT NULL,
  summary_json JSON NOT NULL,
  started_at DATETIME,
  completed_at DATETIME,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY(run_id, trial_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_UPSERT_RUN = """
INSERT INTO perf_benchmark_runs(
  run_id, projection_schema_version, status, target_model, target_protocol,
  dataset_json, manifest_json, started_at, completed_at
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
  projection_schema_version=VALUES(projection_schema_version),
  status=VALUES(status), target_model=VALUES(target_model),
  target_protocol=VALUES(target_protocol), dataset_json=VALUES(dataset_json),
  manifest_json=VALUES(manifest_json), started_at=VALUES(started_at),
  completed_at=VALUES(completed_at)
"""

_UPSERT_TRIAL = """
INSERT INTO perf_benchmark_trials(
  run_id, trial_id, status, workload_kind, workload_config_json,
  summary_json, started_at, completed_at
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
  status=VALUES(status), workload_kind=VALUES(workload_kind),
  workload_config_json=VALUES(workload_config_json),
  summary_json=VALUES(summary_json), started_at=VALUES(started_at),
  completed_at=VALUES(completed_at)
"""
