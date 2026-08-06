from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from perf_benchmark import application
from perf_benchmark.config import ResultsConfig, RemoteSyncConfig
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.post_process import PostProcessExecutions, ResolvedResultSink
from perf_benchmark.results.run_projection import complete_run_projection
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION


class RecordingSink:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.payloads: list[dict[str, object]] = []
        self.executions = []

    def deliver(self, payload, execution) -> None:
        self.payloads.append(dict(payload))
        self.executions.append(execution)
        if self.error is not None:
            raise self.error


def _resolved(sink, *, version: str = "1", config=None):
    return ResolvedResultSink(
        PluginBinding(
            "result-sink",
            "mysql",
            version,
            config=config or {"host": "db.internal", "database": "benchmarks"},
            factory=object(),
        ),
        sink.deliver if sink is not None else lambda _payload, _execution: None,
    )


def _sync(store, sinks):
    return PostProcessExecutions(store.database).sync_pending(sinks)


def _runtime_sync() -> RemoteSyncConfig:
    return RemoteSyncConfig(
        host="mysql.example",
        port=3306,
        user="benchmark",
        password="secret",
        database="perf",
    )


def _completed_run(
    path: Path, *, request_count: int = 0, dataset: dict | None = None
) -> PostProcessExecutions:
    database = ResultDatabase(path)
    facts = PersistedFactIngestion(database)
    store = PostProcessExecutions(database)
    facts.begin_run(
        "run",
        effective_config={
            "target": {
                "model": "model-a",
                "protocol": "openai-chat",
                "api_key": "must-not-leak",
            },
            "dataset": dataset
            or {
                "format": "jsonl",
                "adapter": "openai-messages",
                "builder": "independent",
            },
            "output": {
                "mysql": {
                    "host": "db.internal",
                    "user": "writer",
                    "password": "must-not-leak-either",
                    "database": "benchmarks",
                }
            },
        },
        manifest={
            "dataset": "sha256:dataset",
            "metadata": {
                "engine": "vllm",
                "gpu": "NVIDIA H20",
                "gpu_count": 8,
            },
        },
    )
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"concurrency": 4},
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE trials SET status='completed', completed_at=CURRENT_TIMESTAMP "
            "WHERE trial_id='trial'"
        )
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES ('trial','trial','','overall',?,?,?,?,?)",
            (
                ("total", "value", request_count, "requests", FORMULA_VERSION),
                ("succeeded", "value", request_count, "requests", FORMULA_VERSION),
                ("failed", "value", 0, "requests", FORMULA_VERSION),
                ("request_throughput", "value", 12.5, "req/s", FORMULA_VERSION),
            ),
        )
        connection.executemany(
            """
            INSERT INTO request_results(
              request_id, attempt_id, trial_id, source_request_id,
              outcome, scheduled_ns, started_ns, completed_ns,
              token_offsets_json
            ) VALUES (?, ?, 'trial', ?, 'success', 0, 1, 2, '[]')
            """,
            (
                (f"request-{index}", f"attempt-{index}", f"source-{index}")
                for index in range(request_count)
            ),
        )
    complete_run_projection(database, "run", ("mysql",))
    return store


def test_complete_run_enqueues_one_bounded_projection(tmp_path: Path) -> None:
    store = _completed_run(tmp_path / "results.db", request_count=2_000)
    complete_run_projection(store.database, "run", ("mysql",))

    with sqlite3.connect(store.database.path) as connection:
        rows = connection.execute(
            "SELECT kind, status, attempts, payload_json FROM result_outbox"
        ).fetchall()

    assert len(rows) == 1
    kind, status, attempts, payload_json = rows[0]
    assert (kind, status, attempts) == ("mysql", "pending", 0)
    assert len(payload_json) < 10_000
    assert "must-not-leak" not in payload_json
    assert "db.internal" not in payload_json
    assert "request-1999" not in payload_json
    payload = json.loads(payload_json)
    assert payload["schema_version"] == CURRENT_SCHEMA_VERSION
    assert payload["run"]["run_id"] == "run"
    assert payload["manifest"]["metadata"] == {
        "engine": "vllm",
        "gpu": "NVIDIA H20",
        "gpu_count": 8,
    }
    assert payload["target"] == {"model": "model-a", "protocol": "openai-chat"}
    assert payload["trials"][0]["summary"]["total"] == 2_000


def test_run_projection_uses_canonical_dataset_bindings_and_reads_legacy_format(
    tmp_path: Path,
) -> None:
    canonical = _completed_run(
        tmp_path / "canonical.db",
        dataset={
            "reader": {"kind": "jsonl"},
            "adapter": {"kind": "openai-messages"},
            "builder": {"kind": "independent-request"},
        },
    )
    legacy = _completed_run(tmp_path / "legacy.db")

    def projected_dataset(store: PostProcessExecutions) -> dict:
        with store.database.connect() as connection:
            payload = connection.execute(
                "SELECT payload_json FROM result_outbox WHERE kind='mysql'"
            ).fetchone()[0]
        return json.loads(payload)["dataset"]

    assert projected_dataset(canonical) == {
        "reader": "jsonl",
        "adapter": "openai-messages",
        "builder": "independent-request",
    }
    assert projected_dataset(legacy) == {
        "reader": "jsonl",
        "adapter": "openai-messages",
        "builder": "independent",
    }


def test_run_completion_and_outbox_projection_rollback_together(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "incomplete.db")
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run("run", effective_config={}, manifest={})
    ingestion.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})

    with pytest.raises(RuntimeError, match="incomplete trials"):
        complete_run_projection(database, "run", ("mysql",))

    with database.connect() as connection:
        assert connection.execute("SELECT status FROM runs").fetchone() == ("interrupted",)
        assert connection.execute("SELECT COUNT(*) FROM result_outbox").fetchone() == (0,)


def test_successful_sync_is_idempotent_and_records_post_process_result(
    tmp_path: Path,
) -> None:
    store = _completed_run(tmp_path / "results.db", request_count=3)
    sink = RecordingSink()
    executions = PostProcessExecutions(store.database)
    sinks = {"mysql": _resolved(sink, version="7")}

    first = executions.sync_pending(sinks)
    second = executions.sync_pending(sinks)

    assert (first.attempted, first.delivered, first.failed) == (1, 1, 0)
    assert (second.attempted, second.delivered, second.failed) == (0, 0, 0)
    assert len(sink.payloads) == 1
    assert len(sink.executions) == 1
    assert sink.executions[0].plugin_name == "mysql"
    assert sink.executions[0].plugin_version == "7"
    assert sink.executions[0].config == {
        "host": "db.internal",
        "database": "benchmarks",
        "outbox_id": 1,
    }
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT status, attempts, last_error, payload_json FROM result_outbox"
        ).fetchone() == ("delivered", 1, None, "{}")
        assert connection.execute(
            "SELECT kind, plugin_name, plugin_version, config_json, status, error "
            "FROM post_process_executions"
        ).fetchone() == (
            "mysql",
            "mysql",
            "7",
            json.dumps(sink.executions[0].config, sort_keys=True, separators=(",", ":")),
            "completed",
            None,
        )


def test_missing_sink_resolution_fails_before_creating_placeholder_execution(
    tmp_path: Path,
) -> None:
    store = _completed_run(tmp_path / "results.db")

    with pytest.raises(RuntimeError, match="no resolved result sink"):
        _sync(store, {})

    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT status, attempts, last_error FROM result_outbox"
        ).fetchone() == ("pending", 0, None)
        assert connection.execute(
            "SELECT COUNT(*) FROM post_process_executions"
        ).fetchone() == (0,)

    sink = RecordingSink()
    summary = _sync(store, {"mysql": _resolved(sink)})

    assert (summary.attempted, summary.delivered, summary.failed) == (1, 1, 0)
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT plugin_name, plugin_version, status FROM post_process_executions"
        ).fetchall() == [("mysql", "1", "completed")]


def test_failed_sync_is_retryable_and_does_not_invalidate_completed_run(
    tmp_path: Path,
) -> None:
    store = _completed_run(tmp_path / "results.db", request_count=3)
    failed = _sync(
        store, {"mysql": _resolved(RecordingSink(RuntimeError("database unavailable")))}
    )

    assert (failed.attempted, failed.delivered, failed.failed) == (1, 0, 1)
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "completed"
        assert connection.execute(
            "SELECT status, attempts, last_error FROM result_outbox"
        ).fetchone() == ("pending", 1, "database unavailable")
        assert connection.execute(
            "SELECT status, error FROM post_process_executions"
        ).fetchone() == (
            "failed",
            "database unavailable",
        )

    retry_sink = RecordingSink()
    retried = _sync(store, {"mysql": _resolved(retry_sink)})

    assert (retried.attempted, retried.delivered, retried.failed) == (1, 1, 0)
    assert len(retry_sink.payloads) == 1
    with sqlite3.connect(store.database.path) as connection:
        executions = connection.execute(
            "SELECT status, error FROM post_process_executions ORDER BY rowid"
        ).fetchall()
    assert executions == [
        ("failed", "database unavailable"),
        ("completed", None),
    ]


def test_sync_records_the_same_diagnostic_in_execution_and_outbox(tmp_path: Path) -> None:
    store = _completed_run(tmp_path / "failed-sync.db")
    failed = _sync(
        store,
        {
            "mysql": _resolved(
                RecordingSink(RuntimeError("sync rejected hunter2")),
                config={"host": "db.internal", "accessToken": "hunter2"},
            )
        },
    )

    assert failed.failed == 1
    with sqlite3.connect(store.database.path) as connection:
        execution_error = connection.execute(
            "SELECT error FROM post_process_executions"
        ).fetchone()[0]
        outbox_error = connection.execute("SELECT last_error FROM result_outbox").fetchone()[0]

    assert execution_error == outbox_error == "sync rejected hunter2"


def test_outbox_failure_recording_error_does_not_leave_running_execution(
    tmp_path: Path,
) -> None:
    store = _completed_run(tmp_path / "results.db")
    sinks = {"mysql": _resolved(RecordingSink(RuntimeError("delivery failed")))}
    with sqlite3.connect(store.database.path) as connection:
        connection.execute(
            "CREATE TRIGGER reject_outbox_failure BEFORE UPDATE ON result_outbox "
            "BEGIN SELECT RAISE(FAIL, 'outbox update failed'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="outbox update failed"):
        _sync(store, sinks)

    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT status, error FROM post_process_executions"
        ).fetchall() == [("failed", "delivery failed")]


def test_outbox_delivery_recording_error_preserves_completed_execution(
    tmp_path: Path,
) -> None:
    store = _completed_run(tmp_path / "results.db")
    sinks = {"mysql": _resolved(RecordingSink())}
    with sqlite3.connect(store.database.path) as connection:
        connection.execute(
            "CREATE TRIGGER reject_outbox_delivery BEFORE UPDATE ON result_outbox "
            "BEGIN SELECT RAISE(FAIL, 'outbox delivery mark failed'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="outbox delivery mark failed"):
        _sync(store, sinks)

    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT status, error FROM post_process_executions"
        ).fetchall() == [("completed", None)]


def test_missing_optional_mysql_driver_becomes_post_process_failure(
    tmp_path: Path,
) -> None:
    store = _completed_run(tmp_path / "results.db")

    def missing_driver():
        raise ModuleNotFoundError("No module named 'pymysql'")

    sink = MySqlResultSink(
        MySqlConnectionConfig(
            host="localhost",
            port=3306,
            user="writer",
            password="secret",
            database="benchmarks",
        ),
        driver_loader=missing_driver,
    )
    result = _sync(store, {"mysql": _resolved(sink)})

    assert (result.delivered, result.failed) == (0, 1)
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "completed"
        error = connection.execute(
            "SELECT error FROM post_process_executions WHERE kind='mysql'"
        ).fetchone()[0]
    assert "pymysql" in error


def test_mysql_runtime_config_uses_environment_without_entering_results_config(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("PERF_MYSQL_HOST", "mysql.example")
    monkeypatch.setenv("PERF_MYSQL_PORT", "3307")
    monkeypatch.setenv("PERF_MYSQL_USER", "benchmark")
    monkeypatch.setenv("PERF_MYSQL_PASSWORD", "environment-secret")
    monkeypatch.setenv("PERF_MYSQL_DB", "perf")

    runtime = RemoteSyncConfig.from_environment()
    output = ResultsConfig(database=tmp_path / "results.db", sinks=({"kind": "mysql"},))
    dumped = output.model_dump(mode="json")

    assert runtime.password == "environment-secret"
    assert runtime.host == "mysql.example"
    assert dumped["sinks"] == [{"kind": "mysql", "connect_timeout_s": 5.0}]
    assert "environment-secret" not in json.dumps(dumped)


def test_sqlite_is_mandatory_and_mysql_is_an_additional_sink(tmp_path: Path) -> None:
    local = ResultsConfig(database=tmp_path / "local.db")
    with_mysql = ResultsConfig(
        database=tmp_path / "with-mysql.db",
        sinks=({"kind": "mysql"},),
    )

    assert local.database == tmp_path / "local.db"
    assert not local.remote_enabled
    assert with_mysql.database == tmp_path / "with-mysql.db"
    assert with_mysql.remote_enabled


def test_mysql_sink_checks_connectivity_before_delivery() -> None:
    calls: list[str] = []

    class Cursor:
        def execute(self, query: str) -> None:
            calls.append(query)

        def close(self) -> None:
            calls.append("cursor.close")

    class Connection:
        def cursor(self) -> Cursor:
            return Cursor()

        def close(self) -> None:
            calls.append("connection.close")

    class Driver:
        def connect(self, **kwargs):
            calls.append(kwargs["host"])
            return Connection()

    sink = MySqlResultSink(
        MySqlConnectionConfig("mysql.example", 3306, "u", "p", "db"),
        driver_loader=lambda: Driver(),
    )
    sink.check_connection()
    assert calls == ["mysql.example", "SELECT 1", "cursor.close", "connection.close"]


@pytest.mark.asyncio
async def test_application_boundary_absorbs_post_run_infrastructure_failure(
    tmp_path: Path, monkeypatch
) -> None:
    store = _completed_run(tmp_path / "results.db")
    config = _runtime_sync()

    def broken_sink(*_args) -> None:
        raise RuntimeError("post-run worker failed")

    binding = PluginBinding(
        "result-sink",
        "custom-mysql",
        "9",
        config={"host": "db.internal", "database": "benchmarks"},
        factory=broken_sink,
    )

    await application._sync_mysql_outbox(store, "run", config, binding)

    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "completed"
        assert connection.execute(
            "SELECT plugin_name, plugin_version, config_json, status, error "
            "FROM post_process_executions WHERE kind='mysql'"
        ).fetchone() == (
            "custom-mysql",
            "9",
            '{"database":"benchmarks","host":"db.internal"}',
            "failed",
            "post-run worker failed",
        )


@pytest.mark.asyncio
async def test_application_does_not_duplicate_a_started_sync_failure(
    tmp_path: Path, monkeypatch
) -> None:
    store = _completed_run(tmp_path / "results.db")
    config = _runtime_sync()

    def started_failure(*_args):
        executions = PostProcessExecutions(store.database)
        execution = executions.start("run", "mysql", _resolved(None).binding)
        executions.fail(execution, OSError("outbox update failed"))
        raise OSError("outbox update failed")

    monkeypatch.setattr(application, "_deliver_mysql_outbox", started_failure)

    assert not await application._sync_mysql_outbox(store, "run", config)
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT status, error FROM post_process_executions"
        ).fetchall() == [("failed", "outbox update failed")]


@pytest.mark.asyncio
async def test_application_does_not_duplicate_completed_sync_when_outbox_update_fails(
    tmp_path: Path, monkeypatch
) -> None:
    store = _completed_run(tmp_path / "results.db")
    config = _runtime_sync()

    def completed_then_failed(*_args):
        executions = PostProcessExecutions(store.database)
        execution = executions.start("run", "mysql", _resolved(None).binding)
        executions.complete(execution)
        raise OSError("outbox delivery mark failed")

    monkeypatch.setattr(application, "_deliver_mysql_outbox", completed_then_failed)

    assert not await application._sync_mysql_outbox(store, "run", config)
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT status, error FROM post_process_executions"
        ).fetchall() == [("completed", None)]
