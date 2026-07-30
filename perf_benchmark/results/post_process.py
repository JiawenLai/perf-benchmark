import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.redaction import redact_diagnostic, redact_mapping
from perf_benchmark.results.schema import ResultDatabase, canonical_json


@dataclass(frozen=True, slots=True)
class PostProcessExecution:
    execution_id: str
    run_id: str
    kind: str
    plugin_name: str
    plugin_version: str
    config_json: str

    @property
    def config(self) -> dict[str, object]:
        return json.loads(self.config_json)


class ResultProjectionSink(Protocol):
    def deliver(
        self, payload: Mapping[str, object], execution: PostProcessExecution
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class ResolvedResultSink:
    binding: PluginBinding
    sink: ResultProjectionSink


@dataclass(frozen=True, slots=True)
class SyncSummary:
    attempted: int
    delivered: int
    failed: int


class PostProcessExecutions:
    def __init__(self, database: ResultDatabase) -> None:
        self.database = database
        self._secret_values: dict[str, tuple[str, ...]] = {}

    def start(
        self,
        run_id: str,
        kind: str,
        binding: PluginBinding,
        *,
        invocation: Mapping[str, object] | None = None,
    ) -> PostProcessExecution:
        supplied = {**binding.as_dict()["config"], **(invocation or {})}
        secret_values: list[str] = []
        config_json = canonical_json(redact_mapping(supplied, secret_values=secret_values))
        execution = PostProcessExecution(
            uuid.uuid4().hex,
            run_id,
            kind,
            binding.name,
            binding.version,
            config_json,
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
        self._secret_values[execution.execution_id] = tuple(secret_values)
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

    def fail(self, execution: PostProcessExecution, error: BaseException) -> str:
        message = redact_diagnostic(
            str(error), self._secret_values.get(execution.execution_id, ())
        )
        self._finish(
            execution.execution_id,
            status="failed",
            error=message,
        )
        return message

    def sync_pending(
        self, sinks: Mapping[str, ResolvedResultSink], *, limit: int = 100
    ) -> SyncSummary:
        if limit <= 0:
            raise ValueError("outbox limit must be positive")
        with self.database.connect() as connection:
            records = connection.execute(
                "SELECT outbox_id, run_id, kind, payload_json FROM result_outbox "
                "WHERE status='pending' ORDER BY outbox_id LIMIT ?",
                (limit,),
            ).fetchall()
        delivered = failed = 0
        for outbox_id, run_id, kind, payload_json in records:
            resolved = sinks.get(kind)
            if resolved is None:
                raise RuntimeError(f"no resolved result sink for {kind!r}")
            if resolved.binding.category != "result-sink":
                raise ValueError(
                    f"resolved sink binding has category {resolved.binding.category!r}"
                )
            execution = self.start(
                run_id, kind, resolved.binding, invocation={"outbox_id": outbox_id}
            )
            try:
                resolved.sink.deliver(json.loads(payload_json), execution)
            except Exception as error:
                diagnostic = self.fail(execution, error)
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE result_outbox SET attempts=attempts+1, last_error=? "
                        "WHERE outbox_id=? AND status='pending'",
                        (diagnostic, outbox_id),
                    )
                failed += 1
            else:
                self.complete(execution)
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE result_outbox SET status='delivered', attempts=attempts+1, "
                        "last_error=NULL, payload_json='{}', delivered_at=CURRENT_TIMESTAMP "
                        "WHERE outbox_id=? AND status='pending'",
                        (outbox_id,),
                    )
                delivered += 1
        return SyncSummary(len(records), delivered, failed)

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
                self._secret_values.pop(execution_id, None)
                return
            current = connection.execute(
                "SELECT status FROM post_process_executions WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
        if current is None:
            raise ValueError(f"unknown post-process execution: {execution_id}")
        raise RuntimeError(f"post-process execution {execution_id} is already {current[0]}")
