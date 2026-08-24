from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TypeAlias

from perf_benchmark.core.events import (
    EventEnvelope,
    PermitUnmet,
    RequestAdmissionTerminated,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RunPhase,
    SessionCompleted,
    SessionFailed,
    SessionReady,
    SessionReplaced,
    SessionRunning,
    SessionStarted,
    SessionSupplyExhausted,
    SessionThinking,
)


RequestPayload: TypeAlias = (
    RequestCompleted | RequestFailed | RequestCancelled | RequestRetried | RequestAdmissionTerminated
)
SessionPayload: TypeAlias = (
    SessionStarted
    | SessionReady
    | SessionRunning
    | SessionThinking
    | SessionCompleted
    | SessionFailed
    | SessionReplaced
    | SessionSupplyExhausted
)


@dataclass(frozen=True, slots=True)
class ArrivalFactCommand:
    event_id: str
    trial_id: str
    phase: RunPhase
    monotonic_offset_ns: int
    payload: PermitUnmet


@dataclass(frozen=True, slots=True)
class RequestFactCommand:
    event_id: str
    trial_id: str
    phase: RunPhase
    monotonic_offset_ns: int
    payload: RequestPayload


@dataclass(frozen=True, slots=True)
class SessionFactCommand:
    event_id: str
    trial_id: str
    phase: RunPhase
    monotonic_offset_ns: int
    payload: SessionPayload


@dataclass(frozen=True, slots=True)
class FactBatch:
    arrivals: tuple[ArrivalFactCommand, ...]
    requests: tuple[RequestFactCommand, ...]
    sessions: tuple[SessionFactCommand, ...]
    event_ids: tuple[str, ...]


def classify_fact_batch(events: list[EventEnvelope]) -> FactBatch:
    arrivals: list[ArrivalFactCommand] = []
    requests: list[RequestFactCommand] = []
    sessions: list[SessionFactCommand] = []
    for event in events:
        if isinstance(event.payload, PermitUnmet):
            arrivals.append(ArrivalFactCommand(
                event.event_id, event.trial_id, event.phase, event.monotonic_offset_ns, event.payload
            ))
        elif isinstance(
            event.payload,
            (
                SessionStarted,
                SessionReady,
                SessionRunning,
                SessionThinking,
                SessionCompleted,
                SessionFailed,
                SessionReplaced,
                SessionSupplyExhausted,
            ),
        ):
            sessions.append(SessionFactCommand(
                event.event_id, event.trial_id, event.phase, event.monotonic_offset_ns, event.payload
            ))
        else:
            requests.append(RequestFactCommand(
                event.event_id, event.trial_id, event.phase, event.monotonic_offset_ns, event.payload
            ))
    return FactBatch(
        tuple(arrivals),
        tuple(requests),
        tuple(sessions),
        tuple(event.event_id for event in events),
    )


class _FactAcceptanceLifecycle:
    def __init__(self) -> None:
        self._condition = asyncio.Condition()
        self._closing = False
        self._active = 0

    @asynccontextmanager
    async def admitted(self):
        async with self._condition:
            while self._closing:
                await self._condition.wait()
            self._active += 1
        try:
            yield
        finally:
            async with self._condition:
                self._active -= 1
                if self._closing and self._active == 0:
                    self._condition.notify_all()

    async def begin_close(self) -> None:
        async with self._condition:
            self._closing = True
            try:
                while self._active > 0:
                    await self._condition.wait()
            except asyncio.CancelledError:
                self._closing = False
                self._condition.notify_all()
                raise

    async def finish_close(self) -> None:
        async with self._condition:
            self._closing = False
            self._condition.notify_all()

    async def close_worker(
        self,
        worker: asyncio.Task[None] | None,
        enqueue: Callable[[object | None], Awaitable[asyncio.Task[None]]],
    ) -> asyncio.Task[None] | None:
        if worker is None:
            return None
        await self.begin_close()
        try:
            await asyncio.shield(enqueue(None))
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            await worker
            raise
        return worker if worker.done() and worker.exception() else None
