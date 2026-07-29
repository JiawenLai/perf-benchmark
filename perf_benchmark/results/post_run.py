from __future__ import annotations

from typing import Mapping, NamedTuple, Protocol

from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.post_process import PostProcessExecution, PostProcessExecutions
from perf_benchmark.results.store import SqliteResultStore


class ResultProjectionSink(Protocol):
    def deliver(
        self, payload: Mapping[str, object], execution: PostProcessExecution
    ) -> None: ...


ResolvedResultSink = NamedTuple(
    "ResolvedResultSink", [("binding", PluginBinding), ("sink", ResultProjectionSink)]
)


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
    return (plugin.factory if plugin is not None else RESULT_SINKS.resolve(name).factory)(config)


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


SyncSummary = NamedTuple(
    "SyncSummary", [("attempted", int), ("delivered", int), ("failed", int)]
)


class PostRunSyncService:
    def __init__(
        self,
        repository: SqliteResultStore,
        executions: PostProcessExecutions,
        sinks: Mapping[str, ResolvedResultSink],
    ) -> None:
        self.repository, self.executions, self.sinks = repository, executions, dict(sinks)

    def sync_pending(self, *, limit: int = 100) -> SyncSummary:
        attempted = delivered = failed = 0
        for record in self.repository.pending_outbox(limit=limit):
            resolved = self.sinks.get(record.kind)
            if resolved is None:
                raise RuntimeError(f"no resolved result sink for {record.kind!r}")
            if resolved.binding.category != "result-sink":
                raise ValueError(
                    f"resolved sink binding has category {resolved.binding.category!r}"
                )
            attempted += 1
            execution = self.executions.start(
                record.run_id,
                record.kind,
                resolved.binding,
                invocation={"outbox_id": record.outbox_id},
            )
            try:
                resolved.sink.deliver(record.payload, execution)
            except Exception as error:
                self.executions.fail(execution, error)
                self.repository.mark_outbox_failed(record, error)
                failed += 1
            else:
                self.executions.complete(execution)
                self.repository.mark_outbox_delivered(record)
                delivered += 1
        return SyncSummary(attempted, delivered, failed)
