"""HTTP execution shared by endpoint plugins; protocol logic stays in the plugin."""

from __future__ import annotations

from abc import abstractmethod
import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from contextlib import AsyncExitStack
from copy import deepcopy
import json
from time import perf_counter_ns

import aiohttp

from perf_benchmark.core.lifecycle import REQUEST_BEFORE_SEND
from perf_benchmark.pipeline.contracts import ExecutorPlugin
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.runtime.attempt import AttemptResult
from perf_benchmark.runtime.http import HttpTransport, PreparedBody
from perf_benchmark.runtime.response import Playback, StreamDecoderOverloaded, StreamDecoderPool


@dataclass(slots=True)
class HttpRequestSpec:
    url: str
    parameters: dict
    build_body: Callable
    headers: dict[str, str] = field(default_factory=dict)
    mode: str = "json"
    method: str = "POST"
    retain_output: bool = False
    streaming: bool = False
    playback: Playback = field(default_factory=Playback)


@dataclass(slots=True)
class PreparedRequest:
    spec: HttpRequestSpec
    body: object
    decoder: object

    async def close(self):
        if isinstance(self.body, PreparedBody):
            self.body.release()
        elif isinstance(self.body, aiohttp.payload.Payload):
            await self.body.close()


class HttpExecutorPlugin(ExecutorPlugin):
    async def create_runtime(self, trial, ctx):
        return HttpExecutorRuntime(self, ctx.settings, trial.parameters["concurrency"])

    @abstractmethod
    def build_request(self, turn, history, options, ctx) -> HttpRequestSpec: ...

    @abstractmethod
    def create_decoder(self, request: HttpRequestSpec): ...


class HttpExecutorRuntime:
    def __init__(self, plugin, settings, concurrency):
        self.plugin, self.settings, self.concurrency = plugin, dict(settings), concurrency
        self.transport = HttpTransport(float(settings.get("timeout_seconds", 300)))
        self.decoder = None
        self._preparations = set()
        self._preparation_error = None
        self._prepared = {}
        self._close_task = None

    async def prepare(self, run, ctx):
        if self._close_task is not None or self.decoder is not None:
            raise RuntimeError("runtime prepare must run exactly once")
        self.decoder = StreamDecoderPool(self.concurrency)
        await self.transport.prepare()

    async def prepare_attempt(self, session, turn, history, ctx, attempt):
        if self._close_task is not None:
            raise RuntimeError("HTTP runtime is closed")
        options = {"settings": self.settings, "session": session, "attempt": attempt}
        spec = self.plugin.build_request(turn, dict(history), options, ctx)
        spec.retain_output = turn.context_mode == "live" and session.turns[-1] is not turn
        await intercept_request(spec, session, turn, ctx, attempt)
        task = asyncio.create_task(self._prepare(spec))
        self._preparations.add(task)
        task.add_done_callback(self._prepared_done)
        try:
            return await asyncio.shield(task)
        except Exception as exc:
            if self._preparation_error is exc:
                self._preparation_error = None
            raise

    def _prepared_done(self, task):
        self._preparations.discard(task)
        if not task.cancelled():
            error = task.exception()
            self._preparation_error = self._preparation_error or error

    async def _prepare(self, spec):
        body = await asyncio.to_thread(spec.build_body, spec)
        if isinstance(body, aiohttp.FormData):
            body = body()
        prepared = PreparedRequest(spec, body, None)
        self._prepared[id(prepared)] = prepared
        try:
            prepared.decoder = self.plugin.create_decoder(spec)
        except BaseException:
            await self.release(prepared)
            raise
        return prepared

    async def release(self, prepared):
        if self._prepared.pop(id(prepared), None) is not None:
            await prepared.close()

    async def execute_attempt(self, session, turn, prepared, ctx, attempt, signal):
        result = AttemptResult(turn.id, attempt)
        result.request.attempts = attempt
        result.request.response_mode = "stream" if prepared.spec.streaming else "non_stream"
        request = handle = None
        error = None
        signal.bind(asyncio.current_task().cancel)
        try:
            spec = prepared.spec
            request = self.transport.request(
                spec.url, body=prepared.body, headers=spec.headers, method=spec.method
            )
            async with request as response:
                signal.bind(response.close)
                result.request.started_ns = response.request_started_ns
                result.request.http_status = response.status
                if response.status >= 400:
                    result.error = f"HTTP {response.status}: upstream request rejected"
                    result.error_origin = "service"
                    result.status = "failed"
                    result.retryable = response.status in {429, 502, 503, 504}
                else:
                    loop = asyncio.get_running_loop()
                    handle = self.decoder.open(
                        turn.id,
                        attempt=attempt,
                        decoder=prepared.decoder,
                        mode=spec.mode,
                        on_terminal=lambda: loop.call_soon_threadsafe(response.close),
                        signal=signal,
                        playback=spec.playback,
                    )
                    try:
                        async for chunk in response.chunks():
                            handle.offer(chunk)
                    except Exception:
                        if not handle.terminal.is_set():
                            raise
        except BaseException as exc:
            error = exc
        finally:
            finished_ns = perf_counter_ns()
            if request is not None:
                result.request.started_ns = request.request_started_ns
            if error is not None:
                result.status = (
                    "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
                )
                result.error = type(error).__name__
                result.error_origin = "client" if result.status == "cancelled" else "transport"
                result.retryable = isinstance(
                    error, (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, TimeoutError)
                )
            if error is not None and not isinstance(
                error, (aiohttp.ClientError, TimeoutError, ConnectionError, asyncio.CancelledError)
            ):
                result.fatal_error, result.error_origin = error, "tool"
            result.request.response_completed_ns = finished_ns
            try:
                if handle is not None:
                    decoded = await finish_task(asyncio.create_task(handle.finish(result.status)))
                    result.receive(decoded)
                result.apply_control(signal)
            finally:
                signal.close()
                await self.release(prepared)
            if isinstance(error, StreamDecoderOverloaded):
                ctx.cancellation.cancel(str(error))
                result.fatal_error = error
            if error is not None and not isinstance(error, (Exception, asyncio.CancelledError)):
                raise error
        return result

    async def close_session(self, session):
        pass

    async def close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await finish_task(self._close_task)

    async def _close(self):
        await asyncio.gather(*tuple(self._preparations), return_exceptions=True)
        async with AsyncExitStack() as scope:
            if self.decoder is not None:
                own(scope, self.decoder.close)
            own(scope, self.transport.close)
            for prepared in tuple(self._prepared.values()):
                await self.release(prepared)
            if self._preparation_error is not None:
                raise self._preparation_error


async def intercept_request(spec, session, turn, ctx, attempt):
    request = await ctx.events.intercept(
        REQUEST_BEFORE_SEND,
        {"url": spec.url, "headers": dict(spec.headers), "parameters": deepcopy(spec.parameters)},
        stage="executor",
        trial_id=ctx.trial.id,
        session_id=session.id,
        turn_id=turn.id,
        attempt=attempt,
    )
    if not isinstance(request["url"], str) or not all(
        isinstance(request[key], Mapping) for key in ("headers", "parameters")
    ):
        raise TypeError("request.before_send requires url, headers and parameters")
    parameters = dict(request["parameters"])
    if "messages" in parameters:
        raise ValueError("request parameters must not contain messages")
    if len(json.dumps(parameters, ensure_ascii=False).encode()) > 64 * 1024:
        raise ValueError("inline request parameters exceed 64 KiB")
    spec.url, spec.parameters = request["url"], parameters
    spec.headers = {str(k): str(v) for k, v in request["headers"].items()}
