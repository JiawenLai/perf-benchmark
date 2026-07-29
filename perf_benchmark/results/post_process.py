from __future__ import annotations

import json
import uuid
from typing import Mapping, NamedTuple

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.results.schema import ResultDatabase, canonical_json

_SENSITIVE_KEYS = frozenset(
    "api_key authorization credential password prompt request_body response response_body secret".split()
)


class PostProcessExecution(NamedTuple):
    execution_id: str
    run_id: str
    kind: str
    plugin_name: str
    plugin_version: str
    config_json: str

    @property
    def config(self) -> dict[str, object]:
        return json.loads(self.config_json)


class PostProcessExecutions:
    def __init__(self, database: str | ResultDatabase) -> None:
        self.database = (
            database if isinstance(database, ResultDatabase) else ResultDatabase(database)
        )

    def start(
        self,
        run_id: str,
        kind: str,
        binding: PluginBinding,
        *,
        invocation: Mapping[str, object] | None = None,
    ) -> PostProcessExecution:
        config_json = canonical_json(_redact({**binding.as_dict()["config"], **(invocation or {})}))
        execution = PostProcessExecution(
            uuid.uuid4().hex, run_id, kind, binding.name, binding.version, config_json
        )
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO post_process_executions("
                "execution_id, run_id, kind, plugin_name, plugin_version, config_json, status"
                ") VALUES (?, ?, ?, ?, ?, ?, 'running')",
                (
                    execution.execution_id,
                    run_id,
                    kind,
                    binding.name,
                    binding.version,
                    config_json,
                ),
            )
        return execution

    def complete(
        self,
        execution: PostProcessExecution,
        *,
        artifact_path: str | None = None,
        artifact_hash: str | None = None,
    ) -> None:
        self._finish(
            execution.execution_id,
            status="completed",
            artifact_path=artifact_path,
            artifact_hash=artifact_hash,
        )

    def fail(self, execution: PostProcessExecution, error: BaseException) -> None:
        message = str(error)
        self._finish(
            execution.execution_id,
            status="failed",
            error=f"{type(error).__name__}: sensitive detail redacted"
            if any(
                key in message.casefold() or key.replace("_", " ") in message.casefold()
                for key in _SENSITIVE_KEYS
            )
            else message,
        )

    def _finish(
        self,
        execution_id: str,
        *,
        status: str,
        artifact_path: str | None = None,
        artifact_hash: str | None = None,
        error: str | None = None,
    ) -> None:
        with self.database.connect() as connection:
            updated = connection.execute(
                "UPDATE post_process_executions SET status=?, artifact_path=?, artifact_hash=?, "
                "completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE execution_id=? AND status='running'",
                (status, artifact_path, artifact_hash, error, execution_id),
            )
            if updated.rowcount == 1:
                return
            current = connection.execute(
                "SELECT status FROM post_process_executions WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
        if current is None:
            raise ValueError(f"unknown post-process execution: {execution_id}")
        raise RuntimeError(f"post-process execution {execution_id} is already {current[0]}")


def _redact(value: object) -> object:
    return (
        {
            key: "**********"
            if str(key).casefold().replace("-", "_") in _SENSITIVE_KEYS
            else _redact(item)
            for key, item in value.items()
        }
        if isinstance(value, Mapping)
        else [_redact(item) for item in value]
        if isinstance(value, (list, tuple))
        else value
    )
