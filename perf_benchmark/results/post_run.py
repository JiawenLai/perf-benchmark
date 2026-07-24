from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol

from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.store import SqliteResultStore


class ResultProjectionSink(Protocol):
    def deliver(
        self, payload: Mapping[str, object], execution: PostProcessExecution
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class PostProcessExecution:
    execution_id: str
    run_id: str
    kind: str
    plugin_name: str
    plugin_version: str
    config: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ResolvedResultSink:
    binding: PluginBinding
    sink: ResultProjectionSink


RESULT_SINKS = PluginRegistry("result-sink")


def _build_mysql_sink(config):
    return MySqlResultSink(
        MySqlConnectionConfig(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password.get_secret_value(),
            database=config.database,
            connect_timeout_s=config.connect_timeout_s,
        )
    )


RESULT_SINKS.register(MYSQL_POST_PROCESS_KIND, _build_mysql_sink)


def build_result_sink(name: str, config, plugin=None) -> ResultProjectionSink:
    factory = plugin.factory if plugin is not None else RESULT_SINKS.resolve(name).factory
    return factory(config)


def result_sink_binding(name: str, config) -> PluginBinding:
    return RESULT_SINKS.binding(
        name,
        config={
            "host": config.host,
            "port": config.port,
            "user": config.user,
            "database": config.database,
            "connect_timeout_s": config.connect_timeout_s,
        },
        criticality="post-run",
    )


@dataclass(frozen=True, slots=True)
class SyncSummary:
    attempted: int
    delivered: int
    failed: int


class PostRunSyncService:
    def __init__(
        self,
        repository: SqliteResultStore,
        sinks: Mapping[str, ResolvedResultSink],
    ) -> None:
        self.repository = repository
        self.sinks = dict(sinks)

    def sync_pending(self, *, limit: int = 100) -> SyncSummary:
        attempted = delivered = failed = 0
        for record in self.repository.pending_outbox(limit=limit):
            attempted += 1
            resolved = self.sinks.get(record.kind)
            if resolved is None:
                binding = PluginBinding("result-sink", record.kind, "unknown")
            else:
                binding = resolved.binding
            config = {**dict(binding.config), "outbox_id": record.outbox_id}
            execution_id = self.repository.begin_post_process(
                record.run_id, record.kind, binding.name, binding.version, config
            )
            execution = PostProcessExecution(
                execution_id,
                record.run_id,
                record.kind,
                binding.name,
                binding.version,
                config,
            )
            try:
                if resolved is None:
                    raise RuntimeError(f"no result sink registered for {record.kind!r}")
                resolved.sink.deliver(record.payload, execution)
            except Exception as error:
                self.repository.mark_outbox_failed(record, error)
                self.repository.finish_post_process(
                    execution_id, status="failed", error=str(error)
                )
                failed += 1
            else:
                self.repository.finish_post_process(execution_id, status="completed")
                self.repository.mark_outbox_delivered(record)
                delivered += 1
        return SyncSummary(attempted, delivered, failed)
