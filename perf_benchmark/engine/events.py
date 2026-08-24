from __future__ import annotations
import logging
import time
import secrets
import inspect
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable
from perf_benchmark.core.events import EventEnvelope, EventPayload, PhaseChanged, RunPhase
from perf_benchmark.core.diagnostics import redacted_error


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BestEffortSubscriber:
    name: str
    version: str
    offer: Callable[[EventEnvelope], None]


@dataclass(frozen=True, slots=True)
class SubscriberFailure:
    count: int
    error_type: str
    message: str


class EventPublisher:
    def __init__(
        self,
        sink: Callable[[EventEnvelope], None],
        *,
        critical_sinks: tuple[Callable[[EventEnvelope], None], ...] = (),
        best_effort: tuple[BestEffortSubscriber, ...] = (),
        id_factory: Callable[[], str] | None = None,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        default_phase: RunPhase = RunPhase.STEADY,
    ) -> None:
        self.critical_sinks = (sink, *critical_sinks)
        self.best_effort = tuple(best_effort)
        if len({item.name for item in self.best_effort}) != len(self.best_effort):
            raise ValueError("best-effort subscriber names must be unique")
        self._failures: dict[str, SubscriberFailure] = {}
        self.id_factory = id_factory or (lambda: secrets.token_hex(16))
        self.monotonic_ns = monotonic_ns
        self.origin_ns = monotonic_ns()
        self.default_phase = default_phase
        self.sequence = 0

    @property
    def subscriber_failures(self) -> dict[str, SubscriberFailure]:
        return dict(self._failures)

    async def change_phase(self, run_id: str, trial_id: str, phase: RunPhase) -> None:
        previous = self.default_phase
        if phase is not previous:
            self.default_phase = phase
            await self.publish(run_id, trial_id, PhaseChanged(previous, phase), phase=phase)

    async def publish(
        self,
        run_id: str,
        trial_id: str,
        payload: EventPayload,
        *,
        phase: RunPhase | None = None,
    ) -> EventEnvelope:
        envelope = EventEnvelope(
            event_id=self.id_factory(),
            sequence=self.sequence,
            schema_version=1,
            run_id=run_id,
            trial_id=trial_id,
            phase=phase or self.default_phase,
            wall_time=datetime.now(timezone.utc),
            monotonic_offset_ns=self.monotonic_ns() - self.origin_ns,
            payload=payload,
        )
        self.sequence += 1
        logger.debug(
            "event_publish seq=%s event=%s phase=%s run=%s trial=%s request=%s session=%s",
            envelope.sequence,
            type(payload).__name__,
            envelope.phase.value,
            run_id,
            trial_id,
            getattr(payload, "request_id", None),
            getattr(payload, "session_id", None),
        )
        for sink in self.critical_sinks:
            delivered = sink(envelope)
            if inspect.isawaitable(delivered):
                await delivered
        for subscriber in self.best_effort:
            try:
                if inspect.iscoroutinefunction(subscriber.offer):
                    raise TypeError("best-effort subscriber offer must be synchronous")
                subscriber.offer(envelope)
            except Exception as error:
                previous = self._failures.get(subscriber.name)
                self._failures[subscriber.name] = SubscriberFailure(
                    1 if previous is None else previous.count + 1,
                    type(error).__name__,
                    redacted_error(error),
                )
        return envelope
