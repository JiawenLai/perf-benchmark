from __future__ import annotations

import json
import sqlite3

import pytest

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.results.post_process import PostProcessExecutions
from perf_benchmark.results.schema import ResultDatabase


def test_executions_are_append_only_and_can_only_complete_once(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "post-process.db")
    executions = PostProcessExecutions(database)
    binding = PluginBinding("trial-exporter", "html", "7", config={"comparison": False})

    first = executions.start(
        "run-a", "report", binding, invocation={"format": "html", "output": "first.html"}
    )
    second = executions.start(
        "run-a", "report", binding, invocation={"format": "html", "output": "second.html"}
    )
    executions.complete(first, artifact_path="first.html", artifact_hash="sha256:first")

    with pytest.raises(RuntimeError, match="already completed"):
        executions.fail(first, RuntimeError("late failure"))
    with sqlite3.connect(database.path) as connection:
        rows = connection.execute(
            "SELECT execution_id, plugin_name, plugin_version, config_json, status, "
            "artifact_path, artifact_hash, error FROM post_process_executions ORDER BY rowid"
        ).fetchall()

    assert rows == [
        (
            first.execution_id,
            "html",
            "7",
            json.dumps(first.config, sort_keys=True, separators=(",", ":")),
            "completed",
            "first.html",
            "sha256:first",
            None,
        ),
        (
            second.execution_id,
            "html",
            "7",
            json.dumps(second.config, sort_keys=True, separators=(",", ":")),
            "running",
            None,
            None,
            None,
        ),
    ]
    assert first.execution_id != second.execution_id
    assert first.config == {
        "comparison": False,
        "format": "html",
        "output": "first.html",
    }


def test_execution_configuration_and_errors_are_frozen_and_preserved(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "post-process-failure.db")
    executions = PostProcessExecutions(database)
    plugin_config = {
        "accessToken": "hunter2",
        "credentials": {"client": "client-secret-value"},
        "host": "db.internal",
        "password": "database-secret",
        "extra_headers": {"Authorization": "Bearer credential", "X-Tenant": "tenant-secret"},
        "region": "cn-south",
        "promptBody": {"content": "private prompt body"},
    }
    invocation = {
        "metadata": {"attempt": 4},
        "response_payload": {"content": "private response body"},
        "outbox_id": 4,
    }

    execution = executions.start(
        "run-a",
        "mysql",
        PluginBinding("result-sink", "mysql", "3", config=plugin_config),
        invocation=invocation,
    )
    plugin_config["host"] = "mutated.example"
    invocation["outbox_id"] = 99
    invocation["metadata"]["attempt"] = 99
    retrieved = execution.config
    retrieved["region"] = "mutated"
    executions.fail(
        execution,
        RuntimeError("sync rejected hunter2"),
    )

    safe_execution = executions.start(
        "run-a", "mysql", PluginBinding("result-sink", "mysql", "3")
    )
    executions.fail(safe_execution, RuntimeError("response timeout"))

    with sqlite3.connect(database.path) as connection:
        rows = connection.execute(
            "SELECT config_json, error FROM post_process_executions ORDER BY rowid"
        ).fetchall()
    config_json, error = rows[0]

    assert execution.config == {
        "accessToken": "hunter2",
        "credentials": {"client": "client-secret-value"},
        "extra_headers": {
            "Authorization": "Bearer credential",
            "X-Tenant": "tenant-secret",
        },
        "host": "db.internal",
        "metadata": {"attempt": 4},
        "outbox_id": 4,
        "password": "database-secret",
        "promptBody": {"content": "private prompt body"},
        "region": "cn-south",
        "response_payload": {"content": "private response body"},
    }
    assert json.loads(config_json) == execution.config
    assert error == "sync rejected hunter2"
    assert rows[1][1] == "response timeout"
    assert "hunter2" in config_json + error
    assert "database-secret" in config_json
    assert "private prompt body" in config_json
    assert "private response body" in config_json


def test_configuration_preserves_all_key_variants(tmp_path) -> None:
    executions = PostProcessExecutions(ResultDatabase(tmp_path / "key-variants.db"))

    execution = executions.start(
        "run-a",
        "mysql",
        PluginBinding(
            "result-sink",
            "mysql",
            "3",
            config={
                "client_secret": "client-value",
                "secret_key": "key-value",
                "prompt_text": "private prompt",
                "response_data": "private response",
                "region": "cn-south",
            },
        ),
    )

    assert execution.config == {
        "client_secret": "client-value",
        "prompt_text": "private prompt",
        "region": "cn-south",
        "response_data": "private response",
        "secret_key": "key-value",
    }


def test_diagnostics_preserve_header_values_and_body_details(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "diagnostics.db")
    executions = PostProcessExecutions(database)
    header_execution = executions.start(
        "run-a",
        "mysql",
        PluginBinding(
            "result-sink",
            "mysql",
            "3",
            config={"extra_headers": {"Authorization": "Bearer ZXCVBN123"}},
        ),
    )
    executions.fail(header_execution, RuntimeError("sync rejected ZXCVBN123"))
    body_execution = executions.start(
        "run-a", "mysql", PluginBinding("result-sink", "mysql", "3")
    )
    executions.fail(body_execution, RuntimeError("server rejected prompt: private body"))

    with database.connect() as connection:
        errors = [
            row[0]
            for row in connection.execute(
                "SELECT error FROM post_process_executions ORDER BY rowid"
            )
        ]

    assert errors == ["sync rejected ZXCVBN123", "server rejected prompt: private body"]
