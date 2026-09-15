"""HTTP execution shared by endpoint plugins; protocol logic stays in the plugin."""

from __future__ import annotations

from abc import abstractmethod
import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from contextlib import AsyncExitStack
from time import perf_counter_ns

import aiohttp

from perf_benchmark.pipeline.context import ExecutorContext
from perf_benchmark.pipeline.contracts.executor import (
    AttemptInput,
    AttemptResult,
    ExecutorPlugin,
    ExecutorTrial,
    TurnRequestFacts,
)
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.runtime.attempt import apply_control, receive_result
from perf_benchmark.runtime.http import HttpTransport, PreparedBody
from perf_benchmark.runtime.response import ResponseDecoder, Playback, StreamDecoderOverloaded, StreamDecoderPool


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
    request_facts: TurnRequestFacts | None = None
    response_expectations: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class PreparedRequest:
    input: AttemptInput
    spec: HttpRequestSpec
    body: object
    decoder: object
    request_facts: TurnRequestFacts

    async def close(self):
        if isinstance(self.body, PreparedBody):
            self.body.release()
        elif isinstance(self.body, aiohttp.payload.Payload):
            await self.body.close()


class HttpRequestPlugin(ExecutorPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    def validate_observation(self):
        headers = self.settings.get("headers", {})
        if not isinstance(headers, Mapping):
            raise TypeError("Executor headers must be a mapping")
        if any(key.lower() in {"traceparent", "tracestate"} for key in headers):
            raise ValueError("managed tracing conflicts with Executor trace headers")

    def settings_for_trial(self, trial: ExecutorTrial) -> Mapping[str, object]:
        if trial.request_parameters:
            raise ValueError("this Executor does not accept Trial request_parameters")
        return self.settings

    @abstractmethod
    def build_request(
        self, value: AttemptInput, settings: Mapping[str, object]
    ) -> HttpRequestSpec: ...


class HttpExecutorPlugin(HttpRequestPlugin):
    async def create_runtime(self, trial: ExecutorTrial, ctx: ExecutorContext):
        return HttpExecutorRuntime(self, self.settings_for_trial(trial), ctx.cancellation)

    @abstractmethod
    def create_decoder(self, request: HttpRequestSpec) -> ResponseDecoder: ...


class HttpExecutorRuntime:
    decoder: StreamDecoderPool | None

    def __init__(self, plugin, settings, cancellation):
        self.plugin, self.settings = plugin, dict(settings)
        self.cancellation = cancellation
        self.transport = HttpTransport(float(settings.get("timeout_seconds", 300)))
        self.decoder = None
        self._preparations = set()
        self._preparation_error = None
        self._prepared = {}
        self._close_task = None

    async def prepare(self):
        if self._close_task is not None or self.decoder is not None:
            raise RuntimeError("runtime prepare must run exactly once")
        self.decoder = StreamDecoderPool(self.settings.get("decoder_workers"))
        await self.transport.prepare()

    async def prepare_attempt(self, value: AttemptInput):
        if self._close_task is not None:
            raise RuntimeError("HTTP runtime is closed")
        spec = self.plugin.build_request(value, self.settings)
        self.propagate_trace(value, spec)
        spec.retain_output = value.turn.context_mode == "live" and not value.is_final_turn
        task = asyncio.create_task(self._prepare(value, spec))
        self._preparations.add(task)
        task.add_done_callback(self._prepared_done)
        try:
            return await asyncio.shield(task)
        except Exception as exc:
            if self._preparation_error is exc:
                self._preparation_error = None
            raise

    def propagate_trace(self, value, spec):
        if value.trace_context is not None:
            if any(key.lower() in {"traceparent", "tracestate"} for key in spec.headers):
                raise ValueError("managed tracing conflicts with Executor trace headers")
            spec.headers = {**spec.headers, "traceparent": value.trace_context.traceparent}

    def _prepared_done(self, task):
        self._preparations.discard(task)
        if not task.cancelled():
            error = task.exception()
            self._preparation_error = self._preparation_error or error

    async def _prepare(self, value, spec):
        body = await asyncio.to_thread(spec.build_body, spec)
        if isinstance(body, aiohttp.FormData):
            body = body()
        request_facts = spec.request_facts or TurnRequestFacts(
            value.turn.requested_output_tokens
        )
        prepared = PreparedRequest(value, spec, body, None, request_facts)
        self._prepared[id(prepared)] = prepared
        try:
            prepared.decoder = self._create_response_decoder(spec)
        except BaseException:
            await self.release(prepared)
            raise
        return prepared

    def _create_response_decoder(self, spec):
        return self.plugin.create_decoder(spec)

    async def release(self, prepared):
        if self._prepared.pop(id(prepared), None) is not None:
            await prepared.close()

    async def execute_attempt(self, prepared, signal):
        value = prepared.input
        result = AttemptResult(
            value.turn.id,
            value.attempt,
            request_facts=prepared.request_facts,
        )
        result.request.attempts = value.attempt
        result.request.response_mode = "stream" if prepared.spec.streaming else "non_stream"
        request = handle = None
        error = None
        task = asyncio.current_task()
        assert task is not None
        signal.bind(task.cancel)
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
                    assert self.decoder is not None
                    handle = self.decoder.open(
                        value.turn.id,
                        attempt=value.attempt,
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
                    receive_result(result, decoded)
                apply_control(result, signal)
            finally:
                signal.close()
                await self.release(prepared)
            if isinstance(error, StreamDecoderOverloaded):
                self.cancellation.cancel(str(error))
                result.fatal_error = error
            if error is not None and not isinstance(error, (Exception, asyncio.CancelledError)):
                raise error
        return result

    async def close_session(self, session_id: str):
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
