"""Persistent Session connections with one correlated Attempt at a time."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from contextlib import AsyncExitStack, suppress
from collections.abc import AsyncGenerator
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from time import perf_counter_ns

import aiohttp

from perf_benchmark.pipeline.context import ExecutorContext
from perf_benchmark.pipeline.contracts.executor import (
    AttemptResult,
    ExecutorPlugin,
    ExecutorTrial,
)
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.runtime.attempt import apply_control, receive_result
from perf_benchmark.runtime.http import ReceivedChunk
from perf_benchmark.runtime.http_executor import HttpExecutorRuntime, HttpRequestSpec
from perf_benchmark.runtime.response import ResponseDecoder, StreamDecoderOverloaded


@dataclass(slots=True)
class DuplexRequestSpec(HttpRequestSpec):
    key: tuple[str, int] | None = field(default=None, init=False)
    adapter: object = field(default=None, init=False, repr=False)


class DuplexAdapter(ABC):
    @abstractmethod
    def build_request(self, value, settings) -> DuplexRequestSpec: ...

    @abstractmethod
    def inputs(self, body, request) -> AsyncGenerator[str | bytes, None]:
        """Return an async generator of text/binary WebSocket messages."""

    @abstractmethod
    def decode_event(self, frame) -> tuple[tuple[str, int], object] | None:
        """Return (Attempt key, protocol frame), or None for connection events."""

    @abstractmethod
    def create_decoder(self, request) -> ResponseDecoder: ...

    def initialize(self, request):
        return ()

    @abstractmethod
    def cancel(self, request, consumed_ms) -> Sequence[str | bytes]:
        """Encode generation cancellation and any required context truncation."""


class DuplexExecutorPlugin(ExecutorPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    async def create_runtime(self, trial: ExecutorTrial, ctx: ExecutorContext):
        if trial.request_parameters:
            raise ValueError("this Duplex Executor does not accept Trial request_parameters")
        return DuplexExecutorRuntime(self, self.settings, ctx.cancellation)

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
    ws: aiohttp.ClientWebSocketResponse
    request: DuplexRequestSpec
    reader: asyncio.Task | None = None
    handle: object = None
    done: asyncio.Event | None = None
    error: BaseException | None = None
    healthy: bool = True


class DuplexExecutorRuntime(HttpExecutorRuntime):
    """Reuse HTTP handshake/preparation resources; override the exchange lifecycle."""

    def __init__(self, plugin, settings, cancellation):
        self.adapter_plugin = plugin
        self.adapters, self.connections = {}, {}
        super().__init__(self, settings, cancellation)

    def propagate_trace(self, value, spec):
        """A persistent connection's handshake cannot identify each Attempt.

        Client summaries remain available; message-level propagation belongs to
        a protocol adapter, not changing the handshake on every Turn.
        """

    def build_request(self, value, settings):
        session = value.session
        if session.id not in self.adapters:
            self.adapters[session.id] = self.adapter_plugin.create_adapter(session, self.settings)
        adapter = self.adapters[session.id]
        spec = adapter.build_request(value, settings)
        if not isinstance(spec, DuplexRequestSpec):
            raise TypeError("Duplex adapters must return DuplexRequestSpec")
        spec.key, spec.adapter = (value.turn.id, value.attempt), adapter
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

    async def execute_attempt(self, prepared, signal):
        value = prepared.input
        spec = prepared.spec
        result = AttemptResult(
            value.turn.id,
            value.attempt,
            recoverable=False,
            request_facts=prepared.request_facts,
        )
        result.request.attempts, result.request.response_mode = value.attempt, "stream"
        connection = self.connections.get(value.session.id)
        sender = waiter = cancel_task = handle = None
        task = asyncio.current_task()
        assert task is not None
        signal.bind(task.cancel)
        try:
            async with asyncio.timeout(float(self.settings.get("timeout_seconds", 300))):
                result.request.started_ns = perf_counter_ns()
                if connection is None:
                    ws = await self.transport.websocket(spec.url, spec.headers)
                    connection = _Connection(ws, spec)
                    self.connections[value.session.id] = connection
                    connection.reader = asyncio.create_task(self._receive(connection))
                    await self._send(ws, spec.adapter.initialize(spec))
                if not connection.healthy or connection.handle is not None:
                    raise RuntimeError("previous duplex Attempt has not safely ended")
                if (spec.url, spec.headers) != (connection.request.url, connection.request.headers):
                    raise ValueError("cannot change the URL or headers of an open Session connection")
                response_done = connection.done = asyncio.Event()
                loop = asyncio.get_running_loop()
                assert self.decoder is not None
                handle = self.decoder.open(
                    value.turn.id,
                    attempt=value.attempt,
                    decoder=prepared.decoder,
                    mode="binary",
                    on_terminal=lambda: loop.call_soon_threadsafe(response_done.set),
                    signal=signal,
                    playback=spec.playback,
                    drain_after_signal=True,
                )
                connection.handle = handle
                sender = asyncio.create_task(self._inputs(connection, prepared))
                waiter = asyncio.create_task(response_done.wait())

                async def cancel_generation():
                    sender.cancel()
                    with suppress(asyncio.CancelledError):
                        await sender
                    spec.playback.stop(signal.applied_ns)
                    if signal.action == "fail":
                        connection.healthy = False
                        await connection.ws.close()
                        response_done.set()
                    else:
                        await self._send(
                            connection.ws, spec.adapter.cancel(spec, spec.playback.consumed_ms)
                        )
                        try:
                            async with asyncio.timeout(
                                float(self.settings.get("cancel_timeout_seconds", 2))
                            ):
                                await response_done.wait()
                        except TimeoutError:
                            connection.healthy = False
                            await connection.ws.close()
                            response_done.set()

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
                self.cancellation.cancel(str(exc))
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
                        assert connection is not None
                        result.recoverable = connection.healthy
                    receive_result(result, decoded)
                apply_control(result, signal)
            finally:
                signal.close()
                await self.release(prepared)
                if connection is not None:
                    connection.handle = None
                    if not result.recoverable:
                        connection.healthy = False
                        await connection.ws.close()
        return result

    async def close_session(self, session_id: str):
        connection = self.connections.pop(session_id, None)
        self.adapters.pop(session_id, None)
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
