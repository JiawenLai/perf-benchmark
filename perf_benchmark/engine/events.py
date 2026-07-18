from __future__ import annotations

import time
import uuid
import inspect
from datetime import datetime, timezone
from typing import Callable

from perf_benchmark.core.events import EventEnvelope, EventPayload, RunPhase


class EventPublisher:
    def __init__(
        self,
        sink: Callable[[EventEnvelope], None],
        *,
        id_factory: Callable[[], str] | None = None,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        default_phase: RunPhase = RunPhase.STEADY,
    ) -> None:
        self.sink = sink
        self.id_factory = id_factory or (lambda: uuid.uuid4().hex)
        self.monotonic_ns = monotonic_ns
        self.origin_ns = monotonic_ns()
        self.default_phase = default_phase
        self.sequence = 0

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
        delivered = self.sink(envelope)
        if inspect.isawaitable(delivered):
            await delivered
        return envelope
