from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar

from perf_benchmark.core.events import EventEnvelope, RequestCompleted, RunPhase
from perf_benchmark.core.models import MetricName
from perf_benchmark.engine.support.events import BestEffortSubscriber
from perf_benchmark.results.formulas import request_metric_samples


_CATALOG_SERIES = {
    MetricName.TTFT_MS: "ttft",
    MetricName.TPOT_MS: "tpot",
    MetricName.DECODE_THROUGHPUT: MetricName.DECODE_THROUGHPUT.value,
}
_RING_SIZE = 120


@dataclass(slots=True)
class _RunningMean:
    count: int = 0
    total: float = 0.0

    def add(self, value: float) -> float:
        self.count += 1
        self.total += value
        return self.total / self.count


@dataclass(slots=True)
class UnofficialLiveSeries:
    """In-memory unofficial AM ring for TUI Host charts. Never persisted."""

    _active: ClassVar[UnofficialLiveSeries | None] = None
    _means: dict[str, _RunningMean] = field(default_factory=dict)
    _points: dict[str, deque[float]] = field(default_factory=dict)

    def activate(self) -> None:
        type(self)._active = self

    @classmethod
    def active(cls) -> UnofficialLiveSeries | None:
        return cls._active

    def subscriber(self) -> BestEffortSubscriber:
        return BestEffortSubscriber("unofficial-live-series", "1", self.offer)

    def offer(self, envelope: EventEnvelope) -> None:
        if envelope.phase is RunPhase.WARMUP:
            return
        payload = envelope.payload
        if not isinstance(payload, RequestCompleted):
            return
        for name, value in request_metric_samples(payload.result):
            catalog = _CATALOG_SERIES.get(name)
            if catalog is None:
                continue
            mean = self._means.setdefault(catalog, _RunningMean()).add(float(value))
            ring = self._points.setdefault(catalog, deque(maxlen=_RING_SIZE))
            ring.append(mean)

    def snapshot(self) -> Mapping[str, tuple[float, ...]]:
        return {name: tuple(points) for name, points in self._points.items()}

    def discard(self) -> None:
        self._means.clear()
        self._points.clear()
        if type(self)._active is self:
            type(self)._active = None
