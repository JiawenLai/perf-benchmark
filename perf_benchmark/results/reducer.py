from __future__ import annotations
from dataclasses import dataclass, field
from copy import deepcopy
from collections.abc import Iterable
from perf_benchmark.core.events import (
    AdmissionTerminalOutcome,
    EventEnvelope,
    PermitUnmet,
    PhaseChanged,
    QueueSampled,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RequestAdmissionTerminated,
    RunPhase,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
)
from perf_benchmark.core.models import MetricName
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
        return {
            "count": self.count,
            "mean": self.total / self.count,
            "minimum": self.minimum,
            "maximum": self.maximum,
        }


@dataclass(slots=True)
class OnlineMetricsReducer:
    version = FORMULA_VERSION
    request_total: int = 0
    request_admitted: int = 0
    request_succeeded: int = 0
    request_failed: int = 0
    request_cancelled: int = 0
    policy_cancelled: int = 0
    request_attempts: int = 0
    request_retries: int = 0
    request_rejected: int = 0
    request_expired: int = 0
    unmet_permits: int = 0
    sessions_started: int = 0
    sessions_completed: int = 0
    sessions_failed: int = 0
    metrics: dict[str, _RunningMetric] = field(default_factory=dict)
    session_starts: dict[str, int] = field(default_factory=dict)
    phase_windows: dict[RunPhase, list[int]] = field(default_factory=dict)

    def feed(self, event: EventEnvelope) -> None:
        payload = event.payload
        window = self.phase_windows.setdefault(
            event.phase, [event.monotonic_offset_ns, event.monotonic_offset_ns]
        )
        window[1] = event.monotonic_offset_ns
        if isinstance(payload, PhaseChanged):
            self.phase_windows.setdefault(payload.previous, [0, event.monotonic_offset_ns])[1] = (
                event.monotonic_offset_ns
            )
        if event.phase is RunPhase.WARMUP:
            return
        if isinstance(payload, (RequestCompleted, RequestFailed, RequestCancelled)):
            self.request_attempts += 1
            if isinstance(payload, RequestCancelled):
                self.request_cancelled += 1
                self.policy_cancelled += payload.result.error_code == "response-stream-policy"
            if payload.logical_terminal:
                self.request_total += 1
                self.request_admitted += 1
                if isinstance(payload, RequestCompleted):
                    self.request_succeeded += 1
                elif isinstance(payload, RequestFailed):
                    self.request_failed += 1
            for name, value in request_metric_samples(payload.result):
                self.metrics.setdefault(name, _RunningMetric()).add(value)
        elif isinstance(payload, RequestRetried):
            self.request_retries += 1
        elif isinstance(payload, RequestAdmissionTerminated):
            self.request_total += 1
            if payload.outcome is AdmissionTerminalOutcome.REJECTED:
                self.request_rejected += 1
            elif payload.outcome is AdmissionTerminalOutcome.EXPIRED:
                self.request_expired += 1
        elif isinstance(payload, PermitUnmet):
            self.unmet_permits += 1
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
            self.metrics.setdefault(MetricName.SESSION_DURATION_MS, _RunningMetric()).add(
                (event.monotonic_offset_ns - started) / 1_000_000
            )
        elif isinstance(payload, QueueSampled):
            for name, value in (
                ("pending_sessions", payload.pending_count),
                ("ready_sessions", payload.ready_count),
                ("active_sessions", payload.active_session_count),
                ("in_flight_requests", payload.in_flight_count),
            ):
                self.metrics.setdefault(name, _RunningMetric()).add(value)

    def snapshot(self) -> dict[str, object]:
        session_duration = self.metrics.get(MetricName.SESSION_DURATION_MS)
        measured_ns = sum(
            bounds[1] - bounds[0]
            for phase, bounds in self.phase_windows.items()
            if phase is not RunPhase.WARMUP
        )
        return {
            "formula_version": FORMULA_VERSION,
            "requests": {
                name: getattr(self, f"request_{name}")
                for name in ("total", "succeeded", "failed")
            }
            | {"offered": self.request_total, "admitted": self.request_admitted}
                | {
                    name: getattr(self, f"request_{name}")
                    for name in ("rejected", "expired", "attempts", "retries")
                },
            "cancellations": {
                "policy": self.policy_cancelled,
                "rate": self.policy_cancelled / self.request_total if self.request_total else 0.0,
                "all": self.request_cancelled,
            },
            "permits": {"unmet": self.unmet_permits},
            "sessions": {
                name: getattr(self, f"sessions_{name}")
                for name in ("started", "completed", "failed")
            },
            "actual_active_sessions": (
                session_duration.total * 1_000_000 / max(1, measured_ns)
                if session_duration
                else 0.0
            ),
            "phase_windows": {
                phase.value: {"started_offset_ns": bounds[0], "ended_offset_ns": bounds[1]}
                for phase, bounds in self.phase_windows.items()
            },
            "metrics": {name: metric.snapshot() for name, metric in sorted(self.metrics.items())},
        }


class OnlineProjection:
    """Lifecycle owner for the online view of durably accepted Facts.

    The reducer is deliberately fed only after the Fact WAL has accepted an
    event.  Event IDs are retained for the lifetime of the projection so WAL
    recovery and at-least-once delivery cannot alter the view.  ``replay``
    uses the same reducer and formula as the online path, making convergence
    an explicit, testable contract rather than an implementation accident.
    """

    formula_identity = FORMULA_VERSION

    def __init__(self, reducer_factory=OnlineMetricsReducer) -> None:
        self._reducer_factory = reducer_factory
        self.init()

    def init(self) -> "OnlineProjection":
        self._reducer = self._reducer_factory()
        self._accepted_ids: set[str] = set()
        self._finalized = False
        self._final_snapshot: dict[str, object] | None = None
        return self

    def apply(self, event, *, durable: bool = False) -> bool:
        if self._finalized:
            raise RuntimeError("Online Projection is finalized")
        if not durable:
            raise ValueError("Online Projection accepts only durably accepted Facts")
        event_id = getattr(event, "event_id", None)
        if not event_id:
            raise TypeError("projection event must have an event_id")
        if event_id in self._accepted_ids:
            return False
        self._reducer.feed(event)
        self._accepted_ids.add(event_id)
        return True

    def snapshot(self) -> dict[str, object]:
        value = self._final_snapshot if self._finalized else self._reducer.snapshot()
        return deepcopy(value)

    def finalize(self) -> dict[str, object]:
        if not self._finalized:
            self._final_snapshot = deepcopy(self._reducer.snapshot())
            self._finalized = True
        return self.snapshot()

    @classmethod
    def replay(cls, events: Iterable, reducer_factory=OnlineMetricsReducer) -> dict[str, object]:
        projection = cls(reducer_factory)
        for event in events:
            projection.apply(event, durable=True)
        return projection.finalize()
