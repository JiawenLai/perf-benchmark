from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.post_run import (
    PostRunSyncService,
    ResolvedResultSink,
    build_result_sink,
    result_sink_binding,
)
from perf_benchmark.results.post_process import PostProcessExecutions
from perf_benchmark.results.store import SqliteResultStore
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.ingestion import PersistedFactIngestion


pytestmark = pytest.mark.skipif(
    os.getenv("PERF_RUN_MYSQL_TESTS") != "1",
    reason="set PERF_RUN_MYSQL_TESTS=1 with isolated PERF_MYSQL_* settings",
)


def test_mysql_sync_durably_projects_run_trial_and_execution(tmp_path: Path) -> None:
    import pymysql

    config = RemoteSyncConfig()
    connection = pymysql.connect(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password.get_secret_value(),
        database=config.database,
        connect_timeout=config.connect_timeout_s,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS benchmark_post_process_executions")
            cursor.execute("DROP TABLE IF EXISTS benchmark_trials")
            cursor.execute("DROP TABLE IF EXISTS benchmark_runs")
        connection.commit()
    finally:
        connection.close()

    database = tmp_path / "remote-only.db"
    store = _completed_run(database)
    binding = result_sink_binding(MYSQL_POST_PROCESS_KIND, config)
    service = PostRunSyncService(
        store,
        PostProcessExecutions(store.database),
        {
            MYSQL_POST_PROCESS_KIND: ResolvedResultSink(
                binding, build_result_sink(MYSQL_POST_PROCESS_KIND, config, binding)
            )
        },
    )

    summary = service.sync_pending()

    assert (summary.attempted, summary.delivered, summary.failed) == (1, 1, 0)
    with sqlite3.connect(database) as local:
        local_execution = local.execute(
            "SELECT execution_id, plugin_name, plugin_version, config_json, status "
            "FROM post_process_executions"
        ).fetchone()
    connection = pymysql.connect(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password.get_secret_value(),
        database=config.database,
        connect_timeout=config.connect_timeout_s,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT run_id, status FROM benchmark_runs")
            remote_run = cursor.fetchone()
            cursor.execute("SELECT trial_id, run_id, status FROM benchmark_trials")
            remote_trial = cursor.fetchone()
            cursor.execute(
                "SELECT execution_id, run_id, plugin_name, plugin_version, config_json, status "
                "FROM benchmark_post_process_executions"
            )
            remote_execution = cursor.fetchone()
    finally:
        connection.close()

    assert remote_run == ("run-mysql-integration", "completed")
    assert remote_trial == ("trial-mysql-integration", "run-mysql-integration", "completed")
    assert remote_execution[:1] == local_execution[:1]
    assert remote_execution[1:4] == (
        "run-mysql-integration",
        local_execution[1],
        local_execution[2],
    )
    assert json.loads(remote_execution[4]) == json.loads(local_execution[3])
    assert "password" not in json.loads(remote_execution[4])
    assert (local_execution[4], remote_execution[5]) == ("completed", "completed")

    database.unlink()
    assert not database.exists()
    assert remote_execution[5] == "completed"


def _completed_run(path: Path) -> SqliteResultStore:
    database = ResultDatabase(path)
    facts = PersistedFactIngestion(database)
    store = SqliteResultStore(database)
    facts.begin_run(
        "run-mysql-integration",
        effective_config={"target": {"model": "integration-model"}},
        manifest={"integration": "mysql"},
    )
    facts.begin_trial(
        "trial-mysql-integration",
        "run-mysql-integration",
        workload_kind="fixed-concurrency",
        config={"concurrency": 1},
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE trials SET status='completed', completed_at=CURRENT_TIMESTAMP "
            "WHERE trial_id='trial-mysql-integration'"
        )
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "trial-mysql-integration",
                "trial",
                "",
                "overall",
                "total",
                "value",
                1,
                "requests",
                "1",
            ),
        )
    with database.connect() as connection:
        facts.complete_run("run-mysql-integration", connection=connection)
        store.enqueue_run_projection(
            "run-mysql-integration", (MYSQL_POST_PROCESS_KIND,), connection=connection
        )
    return store
