from __future__ import annotations
from dataclasses import dataclass, field
from perf_benchmark.core.events import EventEnvelope, RequestCompleted, RequestFailed, RunPhase, SessionCompleted, SessionFailed, SessionStarted
from perf_benchmark.results.formulas import FORMULA_VERSION, request_metric_samples

@dataclass(slots=True)
class _RunningMetric:
    count: int = 0
    total: float = 0
    minimum: float | None = None
    maximum: float | None = None
    def add(self, value: float) -> None:
        self.count += 1
        self.total += value
        self.minimum = value if self.minimum is None else min(self.minimum, value)
        self.maximum = value if self.maximum is None else max(self.maximum, value)
    def snapshot(self) -> dict[str, float | int | None]:
        return {"count": self.count, "mean": self.total / self.count,
                "minimum": self.minimum, "maximum": self.maximum}

@dataclass(slots=True)
class OnlineMetricsReducer:
    version = FORMULA_VERSION
    request_total: int = 0
    request_succeeded: int = 0
    request_failed: int = 0
    sessions_started: int = 0
    sessions_completed: int = 0
    sessions_failed: int = 0
    metrics: dict[str, _RunningMetric] = field(default_factory=dict)
    session_starts: dict[str, int] = field(default_factory=dict)
    def feed(self, event: EventEnvelope) -> None:
        if event.phase is not RunPhase.STEADY:
            return
        payload = event.payload
        if isinstance(payload, (RequestCompleted, RequestFailed)):
            self.request_total += 1
            if isinstance(payload, RequestCompleted):
                self.request_succeeded += 1
            else:
                self.request_failed += 1
            for name, value in request_metric_samples(payload.result):
                self.metrics.setdefault(name, _RunningMetric()).add(value)
        elif isinstance(payload, SessionStarted):
            if payload.session_id in self.session_starts:
                raise RuntimeError(f"session already started: {payload.session_id}")
            self.sessions_started += 1
            self.session_starts[payload.session_id] = event.monotonic_offset_ns
        elif isinstance(payload, (SessionCompleted, SessionFailed)):
            started = self.session_starts.pop(payload.session_id, None)
            if started is None:
                raise RuntimeError(f"session terminal event has no start: {payload.session_id}")
            if isinstance(payload, SessionCompleted):
                self.sessions_completed += 1
            else:
                self.sessions_failed += 1
            self.metrics.setdefault("session_duration_ms", _RunningMetric()).add(
                (event.monotonic_offset_ns - started) / 1_000_000
            )
    def snapshot(self) -> dict[str, object]:
        return {
            "formula_version": FORMULA_VERSION,
            "requests": {"total": self.request_total, "succeeded": self.request_succeeded,
                         "failed": self.request_failed},
            "sessions": {"started": self.sessions_started, "completed": self.sessions_completed,
                         "failed": self.sessions_failed},
            "metrics": {name: metric.snapshot() for name, metric in sorted(self.metrics.items())},
        }
