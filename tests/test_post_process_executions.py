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


def test_execution_configuration_and_errors_are_frozen_and_redacted(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "redacted.db")
    executions = PostProcessExecutions(database)
    plugin_config = {
        "host": "db.internal",
        "password": "database-secret",
        "headers": {"Authorization": "Bearer credential", "region": "cn-south"},
        "prompt": {"content": "private prompt body"},
    }
    invocation = {
        "metadata": {"attempt": 4},
        "response_body": {"content": "private response body"},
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
    retrieved["headers"]["region"] = "mutated"
    executions.fail(
        execution,
        RuntimeError("password=database-secret; response body=private response body"),
    )

    with sqlite3.connect(database.path) as connection:
        config_json, error = connection.execute(
            "SELECT config_json, error FROM post_process_executions"
        ).fetchone()

    assert execution.config == {
        "headers": {"Authorization": "**********", "region": "cn-south"},
        "host": "db.internal",
        "metadata": {"attempt": 4},
        "outbox_id": 4,
        "password": "**********",
        "prompt": "**********",
        "response_body": "**********",
    }
    assert json.loads(config_json) == execution.config
    assert error == "RuntimeError: sensitive detail redacted"
    assert "database-secret" not in config_json + error
    assert "private prompt body" not in config_json + error
    assert "private response body" not in config_json + error
