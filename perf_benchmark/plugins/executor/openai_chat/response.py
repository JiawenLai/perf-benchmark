from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from queue import Full, Queue
from threading import BoundedSemaphore, Event
from typing import Any, Callable, Literal, cast

import orjson

from perf_benchmark.core.models import Turn
from perf_benchmark.pipeline.context import TrialContext
from perf_benchmark.pipeline.measurement import OutputEventSample, ResponseTrace
from perf_benchmark.runtime.http import ReceivedChunk
from perf_benchmark.runtime.sse import SSEDecoder


CHUNK_QUEUE_CAPACITY = 8192


class StreamDecoderOverloaded(RuntimeError):
    """The decoder cannot accept another chunk without waiting."""


@dataclass(frozen=True, slots=True)
class DecodedResponse:
    trace: ResponseTrace
    continuation_payload: bytes | None
    output_chars: int
    usage: dict[str, int]
    completed_ns: int | None
    error: BaseException | None
    finish_reason: str | None


class _DecodeState:
    def __init__(
        self,
        turn_id: str,
        mode: Literal["sse", "json"],
        retain_output: bool,
        terminal: Event,
        on_terminal: Callable[[], None],
    ) -> None:
        self.turn_id = turn_id
        self.mode = mode
        self.retain_output = retain_output
        self.terminal = terminal
        self.on_terminal = on_terminal
        self.framing = SSEDecoder() if mode == "sse" else None
        self.body = bytearray()
        self.samples: list[OutputEventSample] = []
        self.usage: dict[str, int] = {}
        self.content_parts: list[str] | None = [] if retain_output else None
        self.reasoning_parts: list[str] | None = [] if retain_output else None
        self.tool_calls: dict[int, dict[str, Any]] | None = (
            {} if retain_output else None
        )
        self.function_call: dict[str, str] | None = (
            {"name": "", "arguments": ""} if retain_output else None
        )
        self.output_chars = 0
        self.first_received_ns: int | None = None
        self.last_received_ns: int | None = None
        self.done = False
        self.error: BaseException | None = None
        self.finish_reason: str | None = None

    def feed(self, chunk: ReceivedChunk) -> None:
        if self.done or self.error is not None or not chunk.data:
            return
        if self.first_received_ns is None:
            self.first_received_ns = chunk.received_ns
        self.last_received_ns = chunk.received_ns
        try:
            if self.mode == "json":
                self.body.extend(chunk.data)
            else:
                self._feed_sse(chunk)
        except BaseException as exc:
            self.error = exc
            self._signal_terminal()

    def finish(self) -> DecodedResponse:
        if self.framing is not None:
            self.framing.finish()
        if self.error is None:
            try:
                if self.mode == "json":
                    self._finish_json()
                else:
                    self._finish_sse()
            except BaseException as exc:
                self.error = exc
        continuation = self._continuation() if self.error is None else None
        return DecodedResponse(
            trace=ResponseTrace(self.turn_id, tuple(self.samples)),
            continuation_payload=continuation,
            output_chars=self.output_chars,
            usage=dict(self.usage),
            completed_ns=self.last_received_ns,
            error=self.error,
            finish_reason=self.finish_reason,
        )

    def _continuation(self) -> bytes | None:
        if self.content_parts is None:
            return None
        message: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(self.content_parts),
        }
        reasoning = "".join(self.reasoning_parts or ())
        if reasoning:
            message["reasoning_content"] = reasoning
        if self.tool_calls:
            message["tool_calls"] = [
                self.tool_calls[index] for index in sorted(self.tool_calls)
            ]
        if self.function_call and any(self.function_call.values()):
            message["function_call"] = self.function_call
        return json.dumps(
            message,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")

    def _feed_sse(self, chunk: ReceivedChunk) -> None:
        assert self.framing is not None
        for event in self.framing.feed(chunk):
            if event.data == "[DONE]":
                self.done = True
                self.last_received_ns = event.received_ns
                self.framing.finish()
                self._signal_terminal()
                return
            self._apply_value(_json_object(event.data, "stream event"), event.received_ns)

    def _finish_sse(self) -> None:
        if not self.done:
            raise RuntimeError("OpenAI stream ended before [DONE]")
        if not self.samples:
            raise RuntimeError("OpenAI stream completed without output chunks")

    def _finish_json(self) -> None:
        if self.first_received_ns is None:
            raise RuntimeError("OpenAI JSON response is empty")
        value = _json_object(self.body, "JSON response")
        self.body.clear()
        choices = value.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("OpenAI JSON response has no choices")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise RuntimeError("OpenAI JSON response choice must be an object")
        message = choice.get("message")
        reason = choice.get("finish_reason")
        self.finish_reason = reason if isinstance(reason, str) and reason in {"stop", "length", "tool_calls", "function_call", "content_filter"} else None
        if not isinstance(message, dict):
            raise RuntimeError("OpenAI JSON response has no message")
        content = message.get("content")
        if not isinstance(content, str):
            content = ""
        reasoning = message.get("reasoning_content", message.get("reasoning", ""))
        if not isinstance(reasoning, str):
            reasoning = ""
        self.output_chars = len(content) + len(reasoning)
        if self.content_parts is not None:
            self.content_parts.append(content)
            if reasoning:
                assert self.reasoning_parts is not None
                self.reasoning_parts.append(reasoning)
            self._retain_complete_tool_calls(message)
        self.output_chars += _tool_output_chars(message)
        self._record_usage(value.get("usage"))

    def _apply_value(self, event: dict[str, Any], received_ns: int) -> None:
        self._record_usage(event.get("usage"))
        chars = 0
        choices = event.get("choices")
        if not isinstance(choices, list):
            return
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            if isinstance(choice.get("finish_reason"), str):
                reason = choice["finish_reason"]
                self.finish_reason = reason if reason in {"stop", "length", "tool_calls", "function_call", "content_filter"} else None
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                continue
            text = delta.get("content")
            thought = delta.get("reasoning_content")
            if not isinstance(thought, str) or not thought:
                thought = delta.get("reasoning")
            if isinstance(text, str) and text:
                if self.content_parts is not None:
                    self.content_parts.append(text)
                chars += len(text)
            if isinstance(thought, str) and thought:
                if self.reasoning_parts is not None:
                    self.reasoning_parts.append(thought)
                chars += len(thought)
            chars += self._tool_delta_chars(delta)
        if chars:
            self.output_chars += chars
            self.samples.append((
                len(self.samples) + 1,
                received_ns,
                chars,
            ))

    def _tool_delta_chars(self, delta: dict[str, Any]) -> int:
        chars = 0
        tool_calls = delta.get("tool_calls")
        if isinstance(tool_calls, list):
            for raw in tool_calls:
                if not isinstance(raw, dict):
                    continue
                function = raw.get("function")
                if not isinstance(function, dict):
                    function = {}
                name = function.get("name")
                arguments = function.get("arguments")
                if isinstance(name, str):
                    chars += len(name)
                if isinstance(arguments, str):
                    chars += len(arguments)
                if self.tool_calls is not None:
                    _merge_tool_call(self.tool_calls, raw, name, arguments)
        function = delta.get("function_call")
        if isinstance(function, dict):
            for key in ("name", "arguments"):
                value = function.get(key)
                if isinstance(value, str):
                    chars += len(value)
                    if self.function_call is not None:
                        self.function_call[key] += value
        return chars

    def _retain_complete_tool_calls(self, message: dict[str, Any]) -> None:
        if self.tool_calls is not None:
            for index, raw in enumerate(message.get("tool_calls") or ()):
                if isinstance(raw, dict):
                    self.tool_calls[index] = raw
        function = message.get("function_call")
        if self.function_call is not None and isinstance(function, dict):
            for key in ("name", "arguments"):
                value = function.get(key)
                if isinstance(value, str):
                    self.function_call[key] = value

    def _record_usage(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                self.usage[name] = value
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
            self.usage["cached_tokens"] = details["cached_tokens"]

    def _signal_terminal(self) -> None:
        if self.terminal.is_set():
            return
        self.terminal.set()
        self.on_terminal()


class StreamDecoderHandle:
    def __init__(
        self,
        pool: StreamDecoderPool,
        shard: int,
        token: int,
        terminal: Event,
        result: Future[DecodedResponse],
    ) -> None:
        self.pool = pool
        self.shard = shard
        self.token = token
        self.terminal = terminal
        self.result = result
        self.closed = False

    def offer(self, chunk: ReceivedChunk) -> None:
        if self.closed:
            raise RuntimeError("stream decoder handle is closed")
        self.pool._offer(self.shard, self.token, chunk)

    async def finish(self) -> DecodedResponse:
        if not self.closed:
            self.closed = True
            self.pool._control(self.shard, ("finish", self.token))
        return await asyncio.wrap_future(self.result)


class StreamDecoderPool:
    def __init__(self, concurrency: int) -> None:
        if concurrency <= 0:
            raise ValueError("decoder concurrency must be positive")
        self.worker_count = min(concurrency, max(1, os.cpu_count() or 1))
        # A network read is not a request or an SSE event. Even one response can
        # burst many fragments before its decoder thread gets scheduled.
        self.chunk_slots = BoundedSemaphore(CHUNK_QUEUE_CAPACITY)
        control_headroom = 2 * concurrency + 8
        self.queues = [
            Queue(maxsize=CHUNK_QUEUE_CAPACITY + control_headroom)
            for _ in range(self.worker_count)
        ]
        self.executor = ThreadPoolExecutor(
            max_workers=self.worker_count,
            thread_name_prefix="perf-stream-decoder",
        )
        self.workers = [
            self.executor.submit(self._work, queue)
            for queue in self.queues
        ]
        self.next_shard = 0
        self.next_token = 0
        self.closed = False
        self.rejection: StreamDecoderOverloaded | None = None

    def open(
        self,
        turn_id: str,
        *,
        mode: Literal["sse", "json"],
        retain_output: bool,
        on_terminal: Callable[[], None],
    ) -> StreamDecoderHandle:
        if self.closed:
            raise RuntimeError("stream decoder pool is closed")
        shard = self.next_shard
        self.next_shard = (self.next_shard + 1) % self.worker_count
        token = self.next_token
        self.next_token += 1
        terminal = Event()
        result: Future[DecodedResponse] = Future()
        state = _DecodeState(turn_id, mode, retain_output, terminal, on_terminal)
        self._control(shard, ("open", token, state, result))
        return StreamDecoderHandle(self, shard, token, terminal, result)

    def _offer(self, shard: int, token: int, chunk: ReceivedChunk) -> None:
        if self.closed:
            raise RuntimeError("stream decoder pool is closed")
        if not self.chunk_slots.acquire(blocking=False):
            self.rejection = self.rejection or StreamDecoderOverloaded(
                "stream decoder queue is full; measurement is invalid"
            )
            raise self.rejection
        try:
            self.queues[shard].put_nowait(("chunk", token, chunk))
        except Full as exc:
            self.chunk_slots.release()
            self.rejection = self.rejection or StreamDecoderOverloaded(
                "stream decoder shard is full; measurement is invalid"
            )
            raise self.rejection from exc

    def _control(self, shard: int, item: object) -> None:
        try:
            self.queues[shard].put_nowait(item)
        except Full as exc:
            raise RuntimeError("stream decoder control queue is full") from exc

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for queue in self.queues:
            queue.put_nowait(("stop",))
        await asyncio.to_thread(self.executor.shutdown, True)
        for worker in self.workers:
            worker.result()
        # Cancellation stops admission; the owner's close must still report the
        # overload as a fatal failure, as background writers do.
        if self.rejection is not None:
            raise self.rejection

    def _work(self, queue: Queue) -> None:
        states: dict[int, tuple[_DecodeState, Future[DecodedResponse]]] = {}
        while True:
            item = cast(tuple, queue.get())
            try:
                kind = item[0]
                if kind == "stop":
                    return
                token = cast(int, item[1])
                if kind == "open":
                    states[token] = (item[2], item[3])
                elif kind == "chunk":
                    state, _ = states[token]
                    try:
                        state.feed(item[2])
                    finally:
                        self.chunk_slots.release()
                elif kind == "finish":
                    state, result = states.pop(token)
                    result.set_result(state.finish())
            except BaseException as exc:
                if len(item) > 1 and isinstance(item[1], int):
                    entry = states.pop(item[1], None)
                    if entry is not None and not entry[1].done():
                        entry[1].set_exception(exc)
                raise
            finally:
                queue.task_done()


async def consume(
    response,
    turn: Turn,
    ctx: TrialContext,
    pool: StreamDecoderPool,
    *,
    retain_output: bool,
    mode: Literal["sse", "json"] = "sse",
) -> tuple[bytes | None, int, int]:
    loop = asyncio.get_running_loop()
    handle = pool.open(
        turn.id,
        mode=mode,
        retain_output=retain_output,
        on_terminal=lambda: loop.call_soon_threadsafe(response.close),
    )
    transport_error: BaseException | None = None
    try:
        async for chunk in response.chunks():
            handle.offer(chunk)
    except BaseException as exc:
        if isinstance(exc, asyncio.CancelledError) or not handle.terminal.is_set():
            transport_error = exc
    decoded = await handle.finish()
    ctx.attach_response(decoded.trace)
    request = turn.measurements.request
    request.finish_reason = decoded.finish_reason
    if decoded.trace.samples:
        request.first_output_ns = decoded.trace.samples[0][1]
        request.last_output_ns = decoded.trace.samples[-1][1]
        request.output_event_count = len(decoded.trace.samples)
    turn.usage.update(decoded.usage)
    if isinstance(transport_error, StreamDecoderOverloaded):
        ctx.cancellation.cancel(str(transport_error))
    if transport_error is not None:
        raise transport_error
    if decoded.error is not None:
        raise decoded.error
    if decoded.completed_ns is None:
        raise RuntimeError("OpenAI response completed without bytes")
    return (
        decoded.continuation_payload,
        decoded.output_chars,
        decoded.completed_ns,
    )


def _tool_output_chars(message: dict[str, Any]) -> int:
    chars = 0
    for raw in message.get("tool_calls") or ():
        if not isinstance(raw, dict):
            continue
        function = raw.get("function")
        if isinstance(function, dict):
            chars += sum(
                len(value)
                for key in ("name", "arguments")
                if isinstance((value := function.get(key)), str)
            )
    function = message.get("function_call")
    if isinstance(function, dict):
        chars += sum(
            len(value)
            for key in ("name", "arguments")
            if isinstance((value := function.get(key)), str)
        )
    return chars


def _merge_tool_call(
    target: dict[int, dict[str, Any]],
    raw: dict[str, Any],
    name: object,
    arguments: object,
) -> None:
    index = raw.get("index")
    if not isinstance(index, int):
        index = 0
    current = target.setdefault(index, {
        "id": "",
        "type": "function",
        "function": {"name": "", "arguments": ""},
    })
    for key in ("id", "type"):
        value = raw.get(key)
        if isinstance(value, str) and value:
            current[key] = value
    function = current["function"]
    if isinstance(name, str):
        function["name"] += name
    if isinstance(arguments, str):
        function["arguments"] += arguments


def _json_object(data: str | bytearray, source: str) -> dict[str, Any]:
    try:
        value = orjson.loads(data)
    except orjson.JSONDecodeError as exc:
        raise RuntimeError(
            f"invalid OpenAI {source}: line {exc.lineno}, column {exc.colno}"
        ) from None
    if not isinstance(value, dict):
        raise TypeError(f"OpenAI {source} must be an object")
    if "error" in value:
        raise RuntimeError(f"OpenAI {source} reported an upstream error")
    return value


__all__ = [
    "DecodedResponse",
    "StreamDecoderHandle",
    "StreamDecoderOverloaded",
    "StreamDecoderPool",
    "consume",
]
