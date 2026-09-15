"""Python HTTP extension Host tests use a small protocol fixture, independent of Rust."""

from unittest.mock import Mock
import asyncio
import json
import traceback
from threading import Event, current_thread
import orjson
import pytest
from perf_benchmark.core.errors import ProtocolError
from perf_benchmark.core.models import Run, Session
from perf_benchmark.pipeline.contracts.executor import AttemptPlan
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.runtime.http import ReceivedChunk
from perf_benchmark.runtime.http_executor import HttpExecutorRuntime
from perf_benchmark.runtime import response as response_runtime
from perf_benchmark.runtime.response import CHUNK_QUEUE_CAPACITY, StreamDecoderOverloaded, StreamDecoderPool, DecodedContent, IncompleteResponse, OutputProgress
from perf_benchmark.runtime.sse import MAX_EVENT_BYTES
from tests.executor.test_openai_chat import _turn, _execute, _prepare
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate

class MockDecoder:
    def __init__(self, mode, retain):
        self.mode, self.retain = mode, retain
        self.content, self.reasoning, self.usage = "", "", {}
        self.done = False

    def feed(self, frame):
        if frame.data == "[DONE]":
            self.done = True
            return OutputProgress(terminal=True)
        try:
            value = orjson.loads(frame.data)
        except orjson.JSONDecodeError:
            raise ProtocolError("invalid mock stream event") from None
        if "error" in value:
            raise ProtocolError("mock upstream error")
        self.usage.update(value.get("usage", {}))
        count = 0
        for choice in value.get("choices", []):
            delta = choice.get("message" if self.mode == "json" else "delta", {})
            text, thought = delta.get("content", ""), delta.get("reasoning", "")
            count += len(text) + len(thought)
            self.content += text
            self.reasoning += thought
        if self.mode == "json":
            self.done = True
            return None
        return OutputProgress(count) if count else None

    def finish(self, status):
        error = None
        chars = len(self.content) + len(self.reasoning)
        if status == "succeeded":
            if not self.done:
                error = IncompleteResponse("before [DONE]")
            elif self.mode == "sse" and not chars:
                error = ProtocolError("without output chunks")
        message = {"role":"assistant", "content":self.content}
        if self.reasoning:
            message["reasoning_content"] = self.reasoning
        body = orjson.dumps(message) if self.retain and status != "failed" and error is None else None
        return DecodedContent(body, chars, self.usage, error=error)

class MockHTTPPlugin(OpenAIChatExecutor):
    def create_decoder(self, spec):
        return MockDecoder(spec.mode, spec.retain_output)


def _runtime(settings, ctx):
    plugin = MockHTTPPlugin(validate(settings))
    return HttpExecutorRuntime(plugin, plugin.settings, ctx.cancellation)


async def _response_runtime(response, ctx, turn):
    runtime = _runtime({"base_url": "http://example.test", "model": "test"}, ctx)
    await runtime.prepare()
    response.status = 200
    response.request_started_ns = 1

    class Request:
        request_started_ns = 1

        async def __aenter__(self):
            return response

        async def __aexit__(self, *args):
            pass

    runtime.transport.request = Mock(return_value=Request())
    return runtime


async def _decode_chunks(chunks):
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=MockDecoder("sse", True),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: None,
    )
    try:
        for chunk in chunks:
            handle.offer(chunk)
        return await handle.finish()
    finally:
        await pool.close()


@pytest.mark.parametrize(
    "tail",
    [
        b"",
        b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',
        b"data: [DONE]",
        b"data: [DONE]\n",
    ],
)
async def test_decoder_requires_complete_done_and_keeps_partial_results(tail):
    decoded = await _decode_chunks(
        [
            ReceivedChunk(
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
                b'data: {"usage":{"completion_tokens":1}}\n\n' + tail,
                10,
            )
        ]
    )
    assert isinstance(decoded.error, RuntimeError)
    assert "before [DONE]" in str(decoded.error)
    assert decoded.trace.samples == ((1, 10, 2),)
    assert decoded.content.usage == {"completion_tokens": 1}
    assert decoded.content.continuation_payload is None


@pytest.mark.parametrize(
    "bad_event",
    [
        b'{"secret-response-body": bad}',
        b'{"error":{"message":"secret-response-body"}}',
    ],
)
async def test_protocol_errors_are_body_free_and_preserve_same_chunk_prefix(bad_event):
    decoded = await _decode_chunks(
        [
            ReceivedChunk(
                b'data: {"choices":[{"delta":{"content":"ok"}}],'
                b'"usage":{"completion_tokens":1}}\n\ndata: ' + bad_event + b"\n\n",
                10,
            )
        ]
    )
    assert isinstance(decoded.error, RuntimeError)
    assert "secret-response-body" not in "".join(traceback.format_exception(decoded.error))
    assert decoded.trace.samples == ((1, 10, 2),)
    assert decoded.content.usage == {"completion_tokens": 1}
    assert decoded.content.continuation_payload is None


async def test_delayed_decoder_keeps_framing_times_and_stops_at_done(monkeypatch):

    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    loads = orjson.loads

    def delayed_loads(value):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5), "test did not release decoder"
        return loads(value)

    monkeypatch.setattr(orjson, "loads", delayed_loads)
    task = asyncio.create_task(
        _decode_chunks(
            [
                ReceivedChunk(b'data: {"choices":\ndata: [{"delta":{"content":"ok"}}]}\n', 10),
                ReceivedChunk(b'\ndata: {"choices":[{"delta":{"content":"z"}}]}\n\n', 20),
                ReceivedChunk(b"data: [DONE]\r", 30),
                ReceivedChunk(b"\n\rdata: {bad}\n\n", 40),
                ReceivedChunk(b"data: " + b"x" * (MAX_EVENT_BYTES + 1), 99),
            ]
        )
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)
    finally:
        release.set()
        decoded = await task
    assert decoded.error is None
    assert decoded.trace.samples == ((1, 20, 2), (2, 20, 1))
    assert decoded.completed_ns == 40
    assert json.loads(decoded.content.continuation_payload)["content"] == "okz"


async def test_done_without_semantic_output_is_not_success():
    decoded = await _decode_chunks(
        [
            ReceivedChunk(
                b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\ndata: [DONE]\n\n',
                10,
            )
        ]
    )
    assert isinstance(decoded.error, RuntimeError)
    assert "without output chunks" in str(decoded.error)
    assert decoded.trace.samples == ()


async def test_decoder_overload_cancels_run_after_publishing_partial_trace(
    monkeypatch,
    trial_context,
):

    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    loads = orjson.loads

    def blocked_loads(value):
        if value == '{"blocked":true}':
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5), "test did not release decoder"
        return loads(value)

    monkeypatch.setattr(orjson, "loads", blocked_loads)

    class Response:
        async def chunks(self):
            yield ReceivedChunk(
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: {"blocked":true}\n\n',
                10,
            )
            await asyncio.wait_for(entered.wait(), 5)
            for _ in range(CHUNK_QUEUE_CAPACITY - 1):
                yield ReceivedChunk(b": pending\n", 20)
            # The next offer runs synchronously before releasing the worker.
            loop.call_soon(release.set)
            yield ReceivedChunk(b": rejected\n", 30)

        def close(self):
            pass

    class Recorder:
        def record_turn(self, turn, trace=None):
            self.trace = trace

    ctx = trial_context("executor")
    ctx.measurements = Recorder()
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    runtime = await _response_runtime(Response(), ctx, turn)
    try:
        result = await _execute(runtime, Session(turns=[turn]), turn, ctx)
        assert isinstance(result.fatal_error, StreamDecoderOverloaded)
    finally:
        release.set()
        with pytest.raises(StreamDecoderOverloaded, match="measurement is invalid"):
            await runtime.close()
    assert ctx.cancellation.is_cancelled()
    assert result.trace.samples == ((1, 10, 2),)
    assert result.request.first_output_ns == 10


async def test_decoder_preserves_timestamps_across_fragmented_events(
    monkeypatch,
) -> None:

    parser_threads = []
    loads = orjson.loads
    feed = response_runtime._DecodeState.feed
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()

    def paused_feed(state, chunk):
        if not release.is_set():
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5), "test did not release decoder"
        return feed(state, chunk)

    def tracked_loads(value):
        parser_threads.append(current_thread().name)
        return loads(value)

    monkeypatch.setattr(orjson, "loads", tracked_loads)
    monkeypatch.setattr(response_runtime._DecodeState, "feed", paused_feed)
    closed = []
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=MockDecoder("sse", True),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: closed.append(True),
    )
    try:
        handle.offer(
            ReceivedChunk(
                b'data: {"choices":[{"delta":{"content":"hel',
                10,
            )
        )
        # A single response can deliver several fragments before its worker runs.
        # Block before parsing: no JSON failure or previous request can cause this.
        await asyncio.wait_for(entered.wait(), 5)
        handle.offer(
            ReceivedChunk(
                b'lo"}}]}\n\ndata: {"choices":[{"delta":{"reasoning":"x"}}]}\n\n',
                20,
            )
        )
        handle.offer(
            ReceivedChunk(
                b'data: {"choices":[],"usage":{"prompt_tokens":2,'
                b'"completion_tokens":2}}\n\ndata: [DO',
                30,
            )
        )
        handle.offer(ReceivedChunk(b"NE]\n\n", 40))
        release.set()
        decoded = await handle.finish()
    finally:
        release.set()
        await pool.close()

    assert decoded.error is None
    assert decoded.content.continuation_payload == (
        b'{"role":"assistant","content":"hello","reasoning_content":"x"}'
    )
    assert decoded.content.output_chars == 6
    assert decoded.content.usage == {"prompt_tokens": 2, "completion_tokens": 2}
    assert tuple(decoded.trace.samples) == ((1, 20, 5), (2, 20, 1))
    assert decoded.completed_ns == 40
    assert closed == [True]
    assert parser_threads
    assert all(name.startswith("perf-stream-decoder") for name in parser_threads)


async def test_decoder_returns_partial_trace_with_parse_error() -> None:
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=MockDecoder("sse", False),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: None,
    )
    try:
        handle.offer(
            ReceivedChunk(
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
                10,
            )
        )
        handle.offer(ReceivedChunk(b"data: {bad}\n\n", 20))
        decoded = await handle.finish()
    finally:
        await pool.close()

    assert tuple(decoded.trace.samples) == ((1, 10, 2),)
    assert isinstance(decoded.error, RuntimeError)
    assert "invalid mock stream event" in str(decoded.error)


async def test_empty_json_response_is_protocol_failure_without_fabricated_timing():
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn", mode="json", attempt=1, decoder=MockDecoder("json", False),
        signal=AttemptSignal(AttemptPlan()), on_terminal=lambda: None,
    )
    try:
        decoded = await handle.finish()
    finally:
        await pool.close()
    assert isinstance(decoded.error, ProtocolError)
    assert str(decoded.error) == "empty JSON response"
    assert decoded.completed_ns is None
    assert decoded.trace.samples == ()


async def test_non_streaming_decoder_uses_last_raw_chunk_as_completion() -> None:
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="json",
        attempt=1,
        decoder=MockDecoder("json", False),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: None,
    )
    try:
        body = (
            b'{"choices":[{"message":{"role":"assistant",'
            b'"content":"answer"}}],"usage":{"completion_tokens":1}}'
        )
        handle.offer(ReceivedChunk(body[:31], 10))
        handle.offer(ReceivedChunk(body[31:], 20))
        decoded = await handle.finish()
    finally:
        await pool.close()

    assert decoded.error is None
    assert decoded.completed_ns == 20
    assert decoded.trace.samples == ()
    assert decoded.content.output_chars == len("answer")


async def test_decoder_offer_fails_instead_of_waiting_when_saturated() -> None:
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=MockDecoder("sse", False),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: None,
    )
    for _ in range(CHUNK_QUEUE_CAPACITY):
        assert pool.chunk_slots.acquire(blocking=False)
    try:
        with pytest.raises(StreamDecoderOverloaded, match="measurement is invalid"):
            handle.offer(ReceivedChunk(b"data: x\n", 10))
    finally:
        for _ in range(CHUNK_QUEUE_CAPACITY):
            pool.chunk_slots.release()
        await handle.finish()
        with pytest.raises(StreamDecoderOverloaded, match="measurement is invalid"):
            await pool.close()
        await pool.close()


async def test_decoder_rejects_oversized_event() -> None:
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=MockDecoder("sse", False),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: None,
    )
    try:
        handle.offer(
            ReceivedChunk(
                b"data: " + b"x" * (MAX_EVENT_BYTES + 1) + b"\n",
                10,
            )
        )
        decoded = await handle.finish()
    finally:
        await pool.close()

    assert isinstance(decoded.error, RuntimeError)
    assert "exceeds 1 MiB" in str(decoded.error)


async def test_transport_failure_keeps_partial_stream_trace(trial_context) -> None:
    class Response:
        async def chunks(self):
            yield ReceivedChunk(
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
                10,
            )
            raise ConnectionError("disconnected")

        def close(self):
            pass

    class Recorder:
        def __init__(self):
            self.traces = []

        def record_turn(self, turn, trace=None):
            self.traces.append(trace)

    run = Run(name="partial")
    ctx = trial_context("executor", run=run)
    recorder = Recorder()
    ctx.measurements = recorder
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    runtime = await _response_runtime(Response(), ctx, turn)
    try:
        result = await _execute(runtime, Session(turns=[turn]), turn, ctx)
    finally:
        await runtime.close()
    assert result.status == "failed"
    assert result.error_origin == "transport"
    assert result.trace.samples == ((1, 10, 2),)


async def test_runtime_keeps_first_close_error_and_releases_body(trial_context):
    ctx = trial_context("executor", run=Run(name="close-errors"))
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    session = Session(turns=[turn])
    session.link()
    runtime = _runtime({"base_url": "http://127.0.0.1:1", "model": "test"}, ctx)
    prepared = await _prepare(runtime, session, turn, ctx)
    closed = []

    class Broken:
        def __init__(self, name):
            self.name = name

        async def close(self):
            closed.append(self.name)
            raise RuntimeError(self.name)

    runtime.transport = Mock(spec=type(runtime.transport), close=Broken("transport").close)
    runtime.decoder = Mock(spec=StreamDecoderPool, close=Broken("decoder").close)
    with pytest.raises(RuntimeError, match="transport") as retained:
        await runtime.close()
    with pytest.raises(RuntimeError, match="transport"):
        await runtime.close()
    assert closed == ["transport", "decoder"]
    assert any("decoder" in note for note in retained.value.__notes__)
    ctx.payloads.close()
    with pytest.raises(ValueError, match="released memoryview"):
        bytes(prepared.body.segments[1])
