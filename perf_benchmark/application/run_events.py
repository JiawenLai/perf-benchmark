"""Bounded Run event publication used by SSE and TUI carriers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class RunEvent:
    run_id: str
    event_id: int
    kind: str
    payload: dict[str, Any]


class RunEventHub:
    def __init__(self, *, queue_size: int = 128) -> None:
        if queue_size <= 0:
            raise ValueError("Run event queue size must be positive")
        self._queue_size = queue_size
        self._next_id = 0
        self._history: list[RunEvent] = []
        self._subscribers: set[asyncio.Queue[RunEvent]] = set()

    def publish(self, run_id: str, kind: str, payload: dict[str, Any] | None = None) -> RunEvent:
        if not run_id or not kind:
            raise ValueError("Run event run_id and kind must not be empty")
        event = RunEvent(run_id, self._next_id, kind, dict(payload or {}))
        self._next_id += 1
        self._history.append(event)
        for queue in tuple(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                self._subscribers.discard(queue)
        return event

    def replay(self, *, after_event_id: int = -1, run_id: str | None = None) -> tuple[RunEvent, ...]:
        return tuple(
            event
            for event in self._history
            if event.event_id > after_event_id and (run_id is None or event.run_id == run_id)
        )

    async def subscribe(
        self, *, after_event_id: int = -1, run_id: str | None = None
    ):
        queue: asyncio.Queue[RunEvent] = asyncio.Queue(self._queue_size)
        for event in self.replay(after_event_id=after_event_id, run_id=run_id):
            queue.put_nowait(event)
        self._subscribers.add(queue)
        try:
            while True:
                event = await queue.get()
                if run_id is None or event.run_id == run_id:
                    yield event
        finally:
            self._subscribers.discard(queue)

