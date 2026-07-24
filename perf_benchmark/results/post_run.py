from __future__ import annotations

from dataclasses import InitVar, dataclass, field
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
    configuration: InitVar[Mapping[str, object]]
    _binding: PluginBinding = field(init=False, repr=False)

    def __post_init__(self, configuration: Mapping[str, object]) -> None:
        object.__setattr__(
            self,
            "_binding",
            PluginBinding(
                "post-process-execution",
                self.plugin_name,
                self.plugin_version,
                config=configuration,
            ),
        )

    @property
    def config(self) -> dict[str, object]:
        return self._binding.as_dict()["config"]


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
            resolved = self.sinks.get(record.kind)
            if resolved is None:
                raise RuntimeError(f"no resolved result sink for {record.kind!r}")
            binding = resolved.binding
            if binding.category != "result-sink":
                raise ValueError(
                    f"resolved sink binding has category {binding.category!r}"
                )
            attempted += 1
            execution_binding = PluginBinding(
                binding.category,
                binding.name,
                binding.version,
                config={**binding.as_dict()["config"], "outbox_id": record.outbox_id},
                capabilities=binding.capabilities,
                criticality=binding.criticality,
            )
            config = execution_binding.config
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
                resolved.sink.deliver(record.payload, execution)
            except Exception as error:
                self.repository.finish_post_process(
                    execution_id, status="failed", error=str(error)
                )
                self.repository.mark_outbox_failed(record, error)
                failed += 1
            else:
                self.repository.finish_post_process(execution_id, status="completed")
                self.repository.mark_outbox_delivered(record)
                delivered += 1
        return SyncSummary(attempted, delivered, failed)
