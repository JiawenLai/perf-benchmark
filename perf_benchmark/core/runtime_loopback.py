from __future__ import annotations

import asyncio
from collections.abc import Sequence

from perf_benchmark.core.runtime_protocol import (
    RuntimeCommand,
    RuntimeCommandKind,
    RuntimeEvent,
    RuntimeEventKind,
    parse_runtime_command,
    parse_runtime_event,
    validate_runtime_command,
    validate_runtime_event,
)


class FakeRuntimePeer:
    """Adapter-side state machine that emits validated RuntimeEvents for tests."""

    def __init__(self, *, hold_execute: bool = False) -> None:
        self._started = False
        self._stopped = False
        self._hold_execute = hold_execute
        self._active_attempt: str | None = None
        self._sequence = 0

    def handle(self, command: RuntimeCommand) -> list[RuntimeEvent]:
        validate_runtime_command(command)
        if self._stopped:
            raise RuntimeError("Runtime peer has already stopped")
        if command.kind is RuntimeCommandKind.START:
            if self._started:
                raise RuntimeError("Runtime peer already started")
            self._started = True
            return [self._event(RuntimeEventKind.READY, command)]
        if not self._started:
            raise RuntimeError("Runtime peer has not started")
        if command.kind is RuntimeCommandKind.HEALTH:
            return [self._event(RuntimeEventKind.HEALTH, command, payload={"ok": True})]
        if command.kind is RuntimeCommandKind.EXECUTE:
            self._active_attempt = command.attempt_id
            events = [
                self._event(RuntimeEventKind.STARTED, command),
                self._event(
                    RuntimeEventKind.DELTA,
                    command,
                    payload={"text": (command.payload or {}).get("text", "ok")},
                ),
            ]
            if not self._hold_execute:
                events.append(self._event(RuntimeEventKind.COMPLETED, command))
                self._active_attempt = None
            return events
        if command.kind is RuntimeCommandKind.CANCEL:
            if self._active_attempt != command.attempt_id:
                raise RuntimeError("cancel targets an inactive attempt")
            self._active_attempt = None
            return [self._event(RuntimeEventKind.CANCELLED, command)]
        if command.kind is RuntimeCommandKind.STOP:
            self._stopped = True
            self._active_attempt = None
            return [self._event(RuntimeEventKind.EXITED, command)]
        raise AssertionError(f"unhandled Runtime command: {command.kind}")

    def _event(
        self,
        kind: RuntimeEventKind,
        command: RuntimeCommand,
        *,
        payload: dict | None = None,
    ) -> RuntimeEvent:
        event = RuntimeEvent(
            kind,
            command.run_id,
            self._sequence,
            trial_id=command.trial_id,
            attempt_id=command.attempt_id,
            payload=payload,
        )
        self._sequence += 1
        validate_runtime_event(event)
        return event


class RuntimeLoopbackSession:
    """Host-side duplex over asyncio queues; stands in for a fake subprocess."""

    def __init__(self, peer: FakeRuntimePeer | None = None) -> None:
        self._peer = peer or FakeRuntimePeer()
        self._commands: asyncio.Queue[dict] = asyncio.Queue()
        self._events: asyncio.Queue[dict] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None

    async def __aenter__(self) -> RuntimeLoopbackSession:
        self._worker = asyncio.create_task(self._run_peer())
        return self

    async def __aexit__(self, *_exc) -> None:
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None

    async def send(self, command: RuntimeCommand) -> None:
        validate_runtime_command(command)
        await self._commands.put(command.as_dict())

    async def recv(self) -> RuntimeEvent:
        return parse_runtime_event(await self._events.get())

    async def run_lifecycle(self, commands: Sequence[RuntimeCommand]) -> list[RuntimeEvent]:
        events: list[RuntimeEvent] = []
        async with self:
            for command in commands:
                await self.send(command)
                while True:
                    event = await self.recv()
                    events.append(event)
                    if command.kind is RuntimeCommandKind.EXECUTE:
                        if event.kind in {
                            RuntimeEventKind.COMPLETED,
                            RuntimeEventKind.FAILED,
                            RuntimeEventKind.CANCELLED,
                        }:
                            break
                    elif event.kind in {
                        RuntimeEventKind.READY,
                        RuntimeEventKind.HEALTH,
                        RuntimeEventKind.CANCELLED,
                        RuntimeEventKind.EXITED,
                    }:
                        break
        return events

    async def _run_peer(self) -> None:
        while True:
            raw = await self._commands.get()
            command = parse_runtime_command(raw)
            for event in self._peer.handle(command):
                await self._events.put(event.as_dict())
