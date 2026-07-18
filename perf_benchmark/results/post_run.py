from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol

from perf_benchmark.results.store import SqliteResultStore


class ResultProjectionSink(Protocol):
    def deliver(self, payload: Mapping[str, object]) -> None: ...


@dataclass(frozen=True, slots=True)
class SyncSummary:
    attempted: int
    delivered: int
    failed: int


class PostRunSyncService:
    def __init__(
        self,
        repository: SqliteResultStore,
        sinks: Mapping[str, ResultProjectionSink],
    ) -> None:
        self.repository = repository
        self.sinks = dict(sinks)

    def sync_pending(self, *, limit: int = 100) -> SyncSummary:
        attempted = delivered = failed = 0
        for record in self.repository.pending_outbox(limit=limit):
            attempted += 1
            try:
                sink = self.sinks.get(record.kind)
                if sink is None:
                    raise RuntimeError(f"no result sink registered for {record.kind!r}")
                sink.deliver(record.payload)
            except Exception as error:
                self.repository.mark_outbox_failed(record, error)
                failed += 1
            else:
                self.repository.mark_outbox_delivered(record)
                delivered += 1
        return SyncSummary(attempted, delivered, failed)
