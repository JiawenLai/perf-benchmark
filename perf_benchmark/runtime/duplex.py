"""Persistent Session connections with one correlated Attempt at a time."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from contextlib import AsyncExitStack, suppress
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from time import perf_counter_ns

import aiohttp

from perf_benchmark.pipeline.contracts.stages import ExecutorPlugin
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.runtime.attempt import AttemptResult
from perf_benchmark.runtime.http import ReceivedChunk
from perf_benchmark.runtime.http_executor import HttpExecutorRuntime, HttpRequestSpec
from perf_benchmark.runtime.response import StreamDecoderOverloaded


@dataclass(slots=True)
class DuplexRequestSpec(HttpRequestSpec):
    key: tuple[str, int] | None = field(default=None, init=False)
    adapter: object = field(default=None, init=False, repr=False)


class DuplexAdapter(ABC):
    @abstractmethod
    def build_request(self, turn, history, options, ctx) -> DuplexRequestSpec: ...

    @abstractmethod
    def inputs(self, body, request) -> AsyncGenerator[str | bytes, None]:
        """Return an async generator of text/binary WebSocket messages."""

    @abstractmethod
    def decode_event(self, frame):
        """Return (Attempt key, protocol frame), or None for connection events."""

    @abstractmethod
    def create_decoder(self, request): ...

    def initialize(self, request):
        return ()

    @abstractmethod
    def cancel(self, request, consumed_ms):
        """Encode generation cancellation and any required context truncation."""


class DuplexExecutorPlugin(ExecutorPlugin):
    async def create_runtime(self, trial, ctx):
        return DuplexExecutorRuntime(self, ctx.settings, trial.parameters["concurrency"])

    @abstractmethod
    def create_adapter(self, session, settings) -> DuplexAdapter: ...


class _CorrelatedDecoder:
    def __init__(self, request):
        self.request = request
        self.decoder = request.adapter.create_decoder(request)
        self.ended = False

    def feed(self, frame):
        event = self.request.adapter.decode_event(frame)
        if event is None or event[0] != self.request.key:
            return None
        progress = self.decoder.feed(event[1])
        if progress is not None and progress.terminal:
            self.ended = True
        return progress

    def finish(self, termination):
        return self.decoder.finish(termination)


@dataclass(slots=True)
class _Connection:
    ws: object
    request: DuplexRequestSpec
    reader: asyncio.Task | None = None
    handle: object = None
    done: asyncio.Event | None = None
    error: BaseException | None = None
    healthy: bool = True


class DuplexExecutorRuntime(HttpExecutorRuntime):
    """Reuse HTTP handshake/preparation resources; override the exchange lifecycle."""

    def __init__(self, plugin, settings, concurrency):
        self.adapter_plugin = plugin
        self.adapters, self.connections = {}, {}
        super().__init__(self, settings, concurrency)

    def build_request(self, turn, history, options, ctx):
        session = options["session"]
        if session.id not in self.adapters:
            self.adapters[session.id] = self.adapter_plugin.create_adapter(session, self.settings)
        adapter = self.adapters[session.id]
        spec = adapter.build_request(turn, history, options, ctx)
        if not isinstance(spec, DuplexRequestSpec):
            raise TypeError("Duplex adapters must return DuplexRequestSpec")
        spec.key, spec.adapter = (turn.id, options["attempt"]), adapter
        return spec

    def create_decoder(self, request):
        return _CorrelatedDecoder(request)

    async def _send(self, ws, messages):
        for message in messages:
            if isinstance(message, str):
                await ws.send_str(message)
            else:
                await ws.send_bytes(message)

    async def _inputs(self, connection, prepared):
        source = prepared.spec.adapter.inputs(prepared.body, prepared.spec)
        try:
            async for message in source:
                await self._send(connection.ws, (message,))
        finally:
            await source.aclose()

    async def _receive(self, connection):
        try:
            while not connection.ws.closed:
                message = await connection.ws.receive()
                received_ns = perf_counter_ns()
                if message.type not in {aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY}:
                    raise ConnectionError("duplex connection ended")
                if connection.handle is not None:
                    data = message.data.encode() if isinstance(message.data, str) else message.data
                    connection.handle.offer(ReceivedChunk(data, received_ns))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            connection.error, connection.healthy = exc, False
            if connection.done is not None:
                connection.done.set()

    async def execute_attempt(self, session, turn, prepared, ctx, attempt, signal):
        spec = prepared.spec
        result = AttemptResult(turn.id, attempt, recoverable=False)
        result.request.attempts, result.request.response_mode = attempt, "stream"
        connection = self.connections.get(session.id)
        sender = waiter = cancel_task = handle = None
        signal.bind(asyncio.current_task().cancel)
        try:
            async with asyncio.timeout(float(self.settings.get("timeout_seconds", 300))):
                result.request.started_ns = perf_counter_ns()
                if connection is None:
                    ws = await self.transport.websocket(spec.url, spec.headers)
                    connection = _Connection(ws, spec)
                    self.connections[session.id] = connection
                    connection.reader = asyncio.create_task(self._receive(connection))
                    await self._send(ws, spec.adapter.initialize(spec))
                if not connection.healthy or connection.handle is not None:
                    raise RuntimeError("previous duplex Attempt has not safely ended")
                if (spec.url, spec.headers) != (connection.request.url, connection.request.headers):
                    raise ValueError("cannot change the URL or headers of an open Session connection")
                connection.done = asyncio.Event()
                loop = asyncio.get_running_loop()
                handle = self.decoder.open(
                    turn.id,
                    attempt=attempt,
                    decoder=prepared.decoder,
                    mode="binary",
                    on_terminal=lambda: loop.call_soon_threadsafe(connection.done.set),
                    signal=signal,
                    playback=spec.playback,
                    drain_after_signal=True,
                )
                connection.handle = handle
                sender = asyncio.create_task(self._inputs(connection, prepared))
                waiter = asyncio.create_task(connection.done.wait())

                async def cancel_generation():
                    sender.cancel()
                    with suppress(asyncio.CancelledError):
                        await sender
                    spec.playback.stop(signal.applied_ns)
                    if signal.action == "fail":
                        connection.healthy = False
                        await connection.ws.close()
                        connection.done.set()
                    else:
                        await self._send(
                            connection.ws, spec.adapter.cancel(spec, spec.playback.consumed_ms)
                        )
                        try:
                            async with asyncio.timeout(
                                float(self.settings.get("cancel_timeout_seconds", 2))
                            ):
                                await connection.done.wait()
                        except TimeoutError:
                            connection.healthy = False
                            await connection.ws.close()
                            connection.done.set()

                def request_cancel():
                    nonlocal cancel_task
                    cancel_task = asyncio.create_task(cancel_generation())

                signal.bind(request_cancel)
                done, _ = await asyncio.wait((sender, waiter), return_when=asyncio.FIRST_COMPLETED)
                if sender in done and not sender.cancelled():
                    sender.result()
                await waiter
                if cancel_task is not None:
                    await cancel_task
                if connection.error is not None:
                    raise connection.error
        except BaseException as exc:
            result.status = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
            result.error, result.error_origin = type(exc).__name__, "transport"
            result.retryable = isinstance(
                exc, (aiohttp.ClientConnectionError, TimeoutError, ConnectionError)
            )
            if isinstance(exc, aiohttp.ClientResponseError):
                result.request.http_status, result.error_origin = exc.status, "service"
                result.retryable = exc.status in {429, 502, 503, 504}
            result.recoverable = connection is None
            if connection is not None:
                connection.healthy = False
            if not isinstance(
                exc, (aiohttp.ClientError, TimeoutError, ConnectionError, asyncio.CancelledError)
            ):
                result.fatal_error = exc
            if isinstance(exc, StreamDecoderOverloaded):
                ctx.cancellation.cancel(str(exc))
        finally:
            for task in (sender, waiter, cancel_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(t for t in (sender, waiter, cancel_task) if t), return_exceptions=True
            )
            result.request.response_completed_ns = perf_counter_ns()
            try:
                if handle is not None:
                    decoded = await finish_task(asyncio.create_task(handle.finish(result.status)))
                    if prepared.decoder.ended and decoded.error is None:
                        if result.error == "ConnectionError":
                            result.status, result.error, result.error_origin = (
                                "succeeded",
                                None,
                                None,
                            )
                        result.recoverable = connection.healthy
                    result.receive(decoded)
                result.apply_control(signal)
            finally:
                signal.close()
                await self.release(prepared)
                if connection is not None:
                    connection.handle = None
                    if not result.recoverable:
                        connection.healthy = False
                        await connection.ws.close()
        return result

    async def close_session(self, session):
        connection = self.connections.pop(session.id, None)
        self.adapters.pop(session.id, None)
        if connection is not None:
            connection.reader.cancel()
            with suppress(asyncio.CancelledError):
                await connection.reader
            await connection.ws.close()

    async def _close(self):
        async with AsyncExitStack() as scope:
            own(scope, super()._close)
            for key in tuple(self.connections):
                connection = self.connections.pop(key)
                connection.reader.cancel()
                await asyncio.gather(connection.reader, return_exceptions=True)
                await connection.ws.close()
            self.adapters.clear()
