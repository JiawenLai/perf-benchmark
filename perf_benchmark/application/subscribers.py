from __future__ import annotations

from perf_benchmark.core.events import RunPhase
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.results.reducer import OnlineMetricsReducer


def build_event_publisher(
    reducer: OnlineMetricsReducer,
    store,
    *,
    default_phase: RunPhase,
) -> EventPublisher:
    return EventPublisher(
        reducer.feed,
        critical_sinks=(store.ingest,),
        default_phase=default_phase,
    )
