import asyncio
import json
from threading import Event, current_thread
from copy import deepcopy
import traceback

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.core.models import ContextMode, Run, Session, Trial, Turn
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor
from perf_benchmark.runtime.http_executor import HttpExecutorRuntime
from perf_benchmark.runtime.attempt import AttemptPlan, AttemptSignal
from perf_benchmark.plugins.executor.openai_chat.response import ChatDecoder
from perf_benchmark.runtime import response as response_runtime
from perf_benchmark.runtime.response import (
    CHUNK_QUEUE_CAPACITY,
    StreamDecoderOverloaded,
    StreamDecoderPool,
)
from perf_benchmark.runtime.http import ReceivedChunk
from perf_benchmark.runtime.sse import MAX_EVENT_BYTES
async def _turn(
    ctx,
    identifier: str,
    content: str,
    *,
    context_mode: ContextMode = "snapshot",
) -> Turn:
    value = (
        {"messages": [{"role": "user", "content": content}]}
        if context_mode == "snapshot"
        else {"role": "user", "content": content}
    )
    payload = json.dumps(value, separators=(",", ":")).encode()
    ref = ctx.payloads.append(payload)
    return Turn(
        id=identifier,
        request_payload_ref=ref,
        reference_output_tokens=3,
        requested_output_tokens=3,
        context_mode=context_mode,
    )


async def _execute(runtime, session, turn, ctx, live_history=None):
    prepared = await runtime.prepare_attempt(
        session, turn, live_history if live_history is not None else {}, ctx, attempt=1
    )
    return await runtime.execute_attempt(
        session, turn, prepared, ctx, attempt=1, signal=AttemptSignal(AttemptPlan())
    )


async def _response_runtime(response, ctx, turn):
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(), {"base_url": "http://example.test", "model": "test"}
    )
    await runtime.prepare(ctx.domain_run, ctx)
    response.status = 200
    response.request_started_ns = 1

    class Request:
        request_started_ns = 1

        async def __aenter__(self):
            return response

        async def __aexit__(self, *args):
            pass

    runtime.transport.request = lambda *args, **kwargs: Request()
    return runtime


async def _decode_chunks(chunks):
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=ChatDecoder("sse", True),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: None,
    )
    try:
        for chunk in chunks:
            handle.offer(chunk)
        return await handle.finish()
    finally:
        await pool.close()


@pytest.mark.parametrize("policy", [None, "fixed", "natural"])
async def test_trial_request_parameters_are_applied_and_isolated(
    trial_context, stage_context, policy,
):
    settings = {
        "base_url": "http://127.0.0.1:1", "model": "default", "stream": True,
        "request_defaults": {"temperature": 0.9, "max_tokens": 50, "top_p": 0.8},
    }
    overrides = {"model": "trial-model", "stream": False, "temperature": 0.1,
                 "thinking": {"enabled": False}, "max_tokens": 100}
    original = deepcopy(overrides)
    trial = Trial(parameters={"max_concurrency": 1, "request_parameters": overrides})
    executor_ctx = stage_context("executor", settings)
    plugin = OpenAIChatExecutor()
    runtime = await plugin.create_runtime(trial, executor_ctx)
    following = await plugin.create_runtime(Trial(parameters={"max_concurrency": 1}), executor_ctx)
    ctx = trial_context("executor")
    turn = await _turn(ctx, "turn", "input")
    if policy:
        turn.metadata["dataset_output_policy"] = policy
    ctx.payloads.seal()
    try:
        overrides["thinking"]["enabled"] = True
        prepared = await runtime.prepare_attempt(Session(turns=[turn]), turn, {}, ctx, attempt=1)
        body = json.loads(b"".join(prepared.body.segments))
        assert body["model"] == "trial-model"
        assert body["stream"] is False
        assert body["temperature"] == 0.1 and body["top_p"] == 0.8
        assert body["thinking"] == {"enabled": False}
        assert body["max_tokens"] == 3  # The dataset target still wins over Trial defaults.
        assert prepared.spec.mode == "json" and prepared.spec.streaming is False
        assert "stream_options" not in body
        if policy == "fixed":
            assert body["ignore_eos"] is True
        assert following.settings == settings
        assert runtime.settings["request_defaults"]["thinking"] == original["thinking"]
        assert executor_ctx.settings == settings
    finally:
        await runtime.close()
        await following.close()
        ctx.payloads.close()


@pytest.mark.parametrize("policy,overrides,match", [
    ("fixed", {"ignore_eos": False}, "fixed output conflicts"),
    ("fixed", {"stop": ["done"]}, "fixed output conflicts"),
    ("natural", {"ignore_eos": True}, "natural output conflicts"),
    (None, {"max_completion_tokens": 10}, "request_defaults must use max_tokens"),
])
async def test_trial_request_parameters_preserve_output_contract(
    trial_context, stage_context, policy, overrides, match,
):
    ctx = trial_context("executor")
    turn = await _turn(ctx, "turn", "input")
    turn.metadata["dataset_output_policy"] = policy
    ctx.payloads.seal()
    runtime = await OpenAIChatExecutor().create_runtime(
        Trial(parameters={"max_concurrency": 1, "request_parameters": overrides}),
        stage_context("executor", {"base_url": "http://127.0.0.1:1", "model": "test"}),
    )
    try:
        with pytest.raises(ValueError, match=match):
            await runtime.prepare_attempt(Session(turns=[turn]), turn, {}, ctx, attempt=1)
    finally:
        await runtime.close()
        ctx.payloads.close()


@pytest.mark.parametrize(
    "requested, default, expected", [(7, 11, 7), (None, 11, 11), (None, None, None)]
)
async def test_request_target_is_independent_of_reference(
    trial_context, requested, default, expected
):
    ctx = trial_context("executor")
    turn = await _turn(ctx, "turn", "input")
    turn.reference_output_tokens = 999
    turn.requested_output_tokens = requested
    ctx.payloads.seal()
    session = Session(turns=[turn])
    defaults = {"max_tokens": default} if default is not None else {}
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {"base_url": "http://127.0.0.1:1", "model": "test", "request_defaults": defaults},
    )
    try:
        if expected is None:
            with pytest.raises(ValueError, match="requested_output_tokens"):
                await runtime.prepare_attempt(session, turn, {}, ctx, attempt=1)
        else:
            prepared = await runtime.prepare_attempt(session, turn, {}, ctx, attempt=1)
            assert json.loads(b"".join(prepared.body.segments))["max_tokens"] == expected
            assert turn.requested_output_tokens == expected
            assert turn.reference_output_tokens == 999
    finally:
        await runtime.close()
        ctx.payloads.close()


@pytest.mark.parametrize(
    "defaults", [{"stop": ["done"]}, {"stop_token_ids": [2]}, {"ignore_eos": False}]
)
async def test_fixed_dataset_rejects_conflicting_stops(trial_context, defaults):
    ctx = trial_context("executor")
    turn = await _turn(ctx, "turn", "input")
    turn.metadata["dataset_output_policy"] = "fixed"
    ctx.payloads.seal()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {"base_url": "http://127.0.0.1:1", "model": "test", "request_defaults": defaults},
    )
    try:
        with pytest.raises(ValueError, match="fixed output conflicts"):
            await runtime.prepare_attempt(Session(turns=[turn]), turn, {}, ctx, attempt=1)
    finally:
        await runtime.close()
        ctx.payloads.close()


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
    from perf_benchmark.plugins.executor.openai_chat import response

    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    loads = response.orjson.loads

    def delayed_loads(value):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5), "test did not release decoder"
        return loads(value)

    monkeypatch.setattr(response.orjson, "loads", delayed_loads)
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
    from perf_benchmark.plugins.executor.openai_chat import response

    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    loads = response.orjson.loads

    def blocked_loads(value):
        if value == '{"blocked":true}':
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5), "test did not release decoder"
        return loads(value)

    monkeypatch.setattr(response.orjson, "loads", blocked_loads)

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
    from perf_benchmark.plugins.executor.openai_chat import response

    parser_threads = []
    loads = response.orjson.loads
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

    monkeypatch.setattr(response.orjson, "loads", tracked_loads)
    monkeypatch.setattr(response_runtime._DecodeState, "feed", paused_feed)
    closed = []
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=ChatDecoder("sse", True),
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
        decoder=ChatDecoder("sse", False),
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
    assert "invalid OpenAI stream event" in str(decoded.error)


async def test_decoder_counts_only_semantic_output_events() -> None:
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="sse",
        attempt=1,
        decoder=ChatDecoder("sse", True),
        signal=AttemptSignal(AttemptPlan()),
        on_terminal=lambda: None,
    )
    try:
        handle.offer(
            ReceivedChunk(
                b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
                b'data: {"choices":[{"delta":{"content":""}}]}\n\n'
                b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
                b'"id":"call-1","type":"function","function":'
                b'{"name":"search","arguments":"{\\"q\\":"}}]}}]}\n\n',
                10,
            )
        )
        handle.offer(
            ReceivedChunk(
                b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
                b'"function":{"arguments":"\\"x\\"}"}}]}}]}\n\n'
                b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
                b'data: {"choices":[],"usage":{"completion_tokens":2}}\n\n'
                b"data: [DONE]\n\n",
                20,
            )
        )
        decoded = await handle.finish()
    finally:
        await pool.close()

    assert decoded.error is None
    assert tuple(decoded.trace.samples) == ((1, 10, 11), (2, 20, 4))
    assert decoded.content.output_chars == 15
    assert decoded.content.usage == {"completion_tokens": 2}
    assert json.loads(decoded.content.continuation_payload) == {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "search", "arguments": '{"q":"x"}'},
            }
        ],
    }


async def test_non_streaming_decoder_uses_last_raw_chunk_as_completion() -> None:
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        mode="json",
        attempt=1,
        decoder=ChatDecoder("json", False),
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
        decoder=ChatDecoder("sse", False),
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
        decoder=ChatDecoder("sse", False),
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


async def test_executor_creates_unprepared_runtime(trial_context, stage_context):
    ctx = stage_context("executor", {"base_url": "http://127.0.0.1:11434", "model": "qwen"})
    trial = trial_context("executor").trial
    trial.parameters["concurrency"] = 1
    runtime = await OpenAIChatExecutor().create_runtime(trial, ctx)
    assert runtime.settings["model"] == "qwen"
    assert runtime.decoder is None
    await runtime.close()


@pytest.mark.parametrize(
    "settings,parameters,match",
    [
        ({"cache_salt_on_cycle": "yes"}, {}, "must be a boolean"),
        ({}, {"request_parameters": {"cache_salt_on_cycle": False}}, "Executor setting"),
        ({"request_defaults": {"cache_salt": "fixed"}}, {}, "managed"),
        ({}, {"request_parameters": {"cache_salt": "fixed"}}, "managed"),
    ],
)
async def test_cycle_cache_salt_configuration_is_strict(stage_context, settings, parameters, match):
    with pytest.raises((TypeError, ValueError), match=match):
        await OpenAIChatExecutor().create_runtime(
            Trial(parameters=parameters),
            stage_context(
                "executor",
                {"base_url": "http://127.0.0.1:1", "model": "test", **settings},
            ),
        )


async def test_cycle_cache_salt_lifecycle(trial_context, stage_context):
    ctx = trial_context("executor", run=Run(name="cycle-salt"))
    original_turn = await _turn(ctx, "original", "same prompt")
    first_turn = await _turn(ctx, "first-1", "same prompt")
    second_turn = await _turn(ctx, "first-2", "same prompt")
    peer_turn = await _turn(ctx, "peer", "same prompt")
    disabled_turn = await _turn(ctx, "disabled", "same prompt")
    ctx.payloads.seal()

    original = Session(id="original-session", turns=[original_turn])
    replay = Session(id="replay-session", turns=[first_turn, second_turn], metadata={"cycle": 1})
    peer = Session(id="peer-session", turns=[peer_turn], metadata={"cycle": 1})
    disabled = Session(id="disabled-session", turns=[disabled_turn], metadata={"cycle": 1})
    for session in (original, replay, peer, disabled):
        session.link()

    runtime = await OpenAIChatExecutor().create_runtime(
        Trial(),
        stage_context(
            "executor",
            {"base_url": "http://127.0.0.1:1", "model": "test"},
        ),
    )
    disabled_runtime = await OpenAIChatExecutor().create_runtime(
        Trial(),
        stage_context(
            "executor",
            {
                "base_url": "http://127.0.0.1:1",
                "model": "test",
                "cache_salt_on_cycle": False,
            },
        ),
    )
    prepared = []
    try:
        for session, turn, attempt in (
            (original, original_turn, 1),
            (replay, first_turn, 1),
            (replay, first_turn, 2),
            (replay, second_turn, 1),
            (peer, peer_turn, 1),
        ):
            prepared.append(await runtime.prepare_attempt(session, turn, {}, ctx, attempt=attempt))
        disabled_prepared = await disabled_runtime.prepare_attempt(
            disabled, disabled_turn, {}, ctx, attempt=1
        )
        bodies = [json.loads(b"".join(value.body.segments)) for value in prepared]
        disabled_body = json.loads(b"".join(disabled_prepared.body.segments))

        assert "cache_salt" not in bodies[0]
        assert "cache_salt" not in disabled_body
        replay_salt = bodies[1]["cache_salt"]
        assert len(replay_salt) == 43
        assert bodies[2]["cache_salt"] == bodies[3]["cache_salt"] == replay_salt
        assert bodies[4]["cache_salt"] != replay_salt
        assert all(
            body["messages"] == [{"role": "user", "content": "same prompt"}] for body in bodies
        )
        assert "cache_salt_applied" not in original_turn.metadata
        assert "cache_salt_applied" not in disabled_turn.metadata
        assert all(
            turn.metadata["cache_salt_applied"] is True
            for turn in (first_turn, second_turn, peer_turn)
        )
        fingerprints = {
            turn.metadata["execution_fingerprint"]
            for turn in (original_turn, first_turn, second_turn, peer_turn)
        }
        assert len(fingerprints) == 1
        assert disabled_turn.metadata["execution_fingerprint"] not in fingerprints
        with ctx.payloads.view(original_turn.request_payload_ref) as payload:
            assert json.loads(bytes(payload)) == {
                "messages": [{"role": "user", "content": "same prompt"}]
            }
    finally:
        await disabled_runtime.close()
        await runtime.close()
        ctx.payloads.close()


async def test_prepared_body_uses_read_only_mmap_segment(trial_context) -> None:
    run = Run(name="mmap-body")
    ctx = trial_context("executor", run=run)
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    session = Session(turns=[turn])
    session.link()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {
            "base_url": "http://127.0.0.1:1",
            "model": "debug",
        },
    )

    prepared = await runtime.prepare_attempt(session, turn, {}, ctx, attempt=1)

    mmap_segment = prepared.body.segments[1]
    assert isinstance(mmap_segment, memoryview)
    assert mmap_segment.readonly
    assert b"question" in bytes(mmap_segment)
    mmap_segment.release()


async def test_openai_stream_records_usage_without_retaining_final_body(
    trial_context,
) -> None:
    received = {}

    async def complete(request):
        received.update(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for event in (
            {
                "choices": [
                    {
                        "delta": {
                            "content": "",
                            "reasoning": "thinking",
                        }
                    }
                ]
            },
            {"choices": [{"delta": {"content": "hello "}}]},
            {"choices": [{"delta": {"content": "world"}, "finish_reason": "stop"}]},
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 7,
                    "completion_tokens": 3,
                    "total_tokens": 10,
                    "prompt_tokens_details": {"cached_tokens": 2},
                },
            },
        ):
            await response.write(f"data: {json.dumps(event)}\n\n".encode())
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {
            "base_url": str(server.make_url("")).rstrip("/"),
            "model": "debug",
        },
    )
    run = Run(name="runtime")
    ctx = trial_context("executor", run=run)
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    session = Session(turns=[turn])
    session.link()
    try:
        await runtime.prepare(run, ctx)
        result = await _execute(runtime, session, turn, ctx)
    finally:
        await runtime.close()
        await server.close()

    assert received["messages"] == [{"role": "user", "content": "question"}]
    assert received["stream_options"] == {"include_usage": True}
    assert result.continuation_payload is None
    assert result.request.output_chars == len("hello worldthinking")
    assert result.usage == {
        "prompt_tokens": 7,
        "completion_tokens": 3,
        "total_tokens": 10,
        "cached_tokens": 2,
    }
    assert result.request.response_mode == "stream"
    assert result.request.output_event_count == 3
    started_ns = result.request.started_ns
    first_output_ns = result.request.first_output_ns
    assert started_ns is not None and first_output_ns is not None
    assert started_ns <= first_output_ns
    assert not hasattr(turn, "response_messages")


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("include_usage", [None, False, True])
async def test_executor_settings_build_body_and_select_matching_decoder(
    stream, include_usage, trial_context
):
    requests = []
    parameters = {
        "ignore_eos": True,
        "thinking": True,
        "temperature": 0.1,
        "max_tokens": 5,
    }
    if include_usage is not None:
        parameters["stream_options"] = {"include_usage": include_usage}

    async def complete(request):
        body = await request.json()
        requests.append(body)
        if not body["stream"]:
            return web.json_response(
                {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
            )
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        if body["stream_options"]["include_usage"]:
            await response.write(b'data: {"usage":{"completion_tokens":1}}\n\n')
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        ctx = trial_context("executor")
        turn = await _turn(ctx, "turn", "question")
        turn.requested_output_tokens = None
        ctx.payloads.seal()
        runtime = HttpExecutorRuntime(
            OpenAIChatExecutor(),
            {
                "base_url": str(server.make_url("")),
                "model": "configured-model",
                "stream": stream,
                "request_defaults": parameters,
            },
        )
        try:
            await runtime.prepare(ctx.domain_run, ctx)
            result = await _execute(runtime, Session(turns=[turn]), turn, ctx)
        finally:
            await runtime.close()
            await ctx.events.close()

    (body,) = requests
    assert body["messages"] == [{"role": "user", "content": "question"}]
    assert body["model"] == "configured-model" and body["max_tokens"] == 5
    assert body["ignore_eos"] is True and body["thinking"] is True
    assert body["temperature"] == 0.1 and body["stream"] is stream
    assert result.status == "succeeded"
    assert result.request.response_mode == ("stream" if stream else "non_stream")
    assert parameters.get("stream_options") == (
        None if include_usage is None else {"include_usage": include_usage}
    )
    if not stream:
        assert "stream_options" not in body
        assert result.request.first_output_ns is None and result.trace.samples == ()
    else:
        assert body["stream_options"] == {"include_usage": include_usage is not False}
        assert result.request.first_output_ns is not None
        assert result.usage == ({} if include_usage is False else {"completion_tokens": 1})


async def test_openai_stream_submits_one_terminal_trace(
    trial_context,
) -> None:
    async def complete(request):
        await request.json()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        # Exercise many semantic events, not an unpaced transport burst at C=1.
        await response.write(
            b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n' * 65 + b"data: [DONE]\n\n"
        )
        return response

    class Recorder:
        def __init__(self):
            self.traces = []

        def record_turn(self, turn, trace=None):
            self.traces.append(trace)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {
            "base_url": str(server.make_url("")).rstrip("/"),
            "model": "debug",
        },
    )
    run = Run(name="runtime")
    ctx = trial_context("executor", run=run)
    recorder = Recorder()
    ctx.measurements = recorder
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    turn.requested_output_tokens = 65
    session = Session(turns=[turn])
    session.link()
    try:
        await runtime.prepare(run, ctx)
        result = await _execute(runtime, session, turn, ctx)
    finally:
        await runtime.close()
        await server.close()

    assert recorder.traces == []
    assert len(result.trace.samples) == result.request.output_event_count
    assert result.trace.samples[0][0] == 1
    assert result.trace.samples[-1][0] == 65


async def test_openai_stream_retains_only_required_multiturn_history(
    trial_context,
) -> None:
    requests = []

    async def complete(request):
        requests.append(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"answer"}}]}\n\n')
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {
            "base_url": str(server.make_url("")).rstrip("/"),
            "model": "debug",
        },
    )
    run = Run(name="runtime")
    ctx = trial_context("executor", run=run)
    first = await _turn(ctx, "turn-1", "first", context_mode="live")
    second = await _turn(ctx, "turn-2", "second", context_mode="live")
    ctx.payloads.seal()
    session = Session(id="session", turns=[first, second])
    session.link()
    try:
        await runtime.prepare(run, ctx)
        live_history = {}
        first_result = await _execute(runtime, session, first, ctx, live_history)
        first.succeed()
        live_history[first.id] = first_result.continuation_payload
        second_result = await _execute(runtime, session, second, ctx, live_history)
    finally:
        await runtime.close()
        await server.close()

    assert first_result.continuation_payload == (b'{"role":"assistant","content":"answer"}')
    assert second_result.continuation_payload is None
    assert requests[1]["messages"] == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "second"},
    ]


async def test_recorded_multiturn_uses_dataset_answer_not_measured_answer(
    trial_context,
) -> None:
    requests = []

    async def complete(request):
        requests.append(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"measured answer"}}]}\n\n')
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {
            "base_url": str(server.make_url("")).rstrip("/"),
            "model": "debug",
        },
    )
    run = Run(name="runtime")
    ctx = trial_context("executor", run=run)
    first = await _turn(ctx, "turn-1", "first", context_mode="recorded")
    second = await _turn(ctx, "turn-2", "second", context_mode="recorded")
    recorded = json.dumps(
        {"role": "assistant", "content": "recorded answer"},
        separators=(",", ":"),
    ).encode()
    first.recorded_response_payload_ref = ctx.payloads.append(recorded)
    second.recorded_response_payload_ref = ctx.payloads.append(recorded)
    ctx.payloads.seal()
    session = Session(id="session", turns=[first, second])
    session.link()
    try:
        await runtime.prepare(run, ctx)
        result = await _execute(runtime, session, first, ctx)
        first.succeed()
        await _execute(runtime, session, second, ctx)
    finally:
        await runtime.close()
        await server.close()

    assert result.continuation_payload is None
    assert requests[1]["messages"] == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "recorded answer"},
        {"role": "user", "content": "second"},
    ]


async def test_openai_chat_rejects_non_chat_input(trial_context) -> None:
    run = Run(name="runtime")
    ctx = trial_context("executor", run=run)
    turn = await _turn(ctx, "turn", "input")
    ctx.payloads.seal()
    turn.input_kind = "embedding"
    session = Session(turns=[turn])
    session.link()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {"base_url": "http://127.0.0.1:1", "model": "debug"},
    )
    try:
        with pytest.raises(TypeError, match="requires chat input"):
            await _execute(runtime, session, turn, ctx)
    finally:
        await runtime.close()


async def test_openai_non_streaming_parses_response_in_request_memory(
    trial_context,
) -> None:
    received = {}

    async def complete(request):
        received.update(await request.json())
        return web.json_response(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "non-stream answer",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 4,
                    "completion_tokens": 3,
                    "total_tokens": 7,
                },
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(),
        {
            "base_url": str(server.make_url("")).rstrip("/"),
            "model": "debug",
            "stream": False,
        },
    )
    run = Run(name="runtime")
    ctx = trial_context("executor", run=run)
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    session = Session(turns=[turn])
    session.link()
    try:
        await runtime.prepare(run, ctx)
        result = await _execute(runtime, session, turn, ctx)
    finally:
        await runtime.close()
        await server.close()

    assert received["stream"] is False
    assert "stream_options" not in received
    assert result.continuation_payload is None
    assert result.request.output_chars == len("non-stream answer")
    assert result.usage == {
        "prompt_tokens": 4,
        "completion_tokens": 3,
        "total_tokens": 7,
    }
    request = result.request
    assert request.response_mode == "non_stream"
    assert request.output_event_count == 0
    assert request.first_output_ns is None
    assert request.last_output_ns is None
    assert request.response_completed_ns is not None


@pytest.mark.parametrize("send", [False, True])
async def test_runtime_releases_unsent_body_with_retained_preparation(trial_context, send):
    ctx = trial_context("executor", run=Run(name="release"))
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    session = Session(turns=[turn])
    session.link()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(), {"base_url": "http://127.0.0.1:1", "model": "test"}
    )
    prepared = await runtime.prepare_attempt(session, turn, {}, ctx, attempt=1)
    retained = []
    if send:
        try:
            # Failure before entering the aiohttp request context still owns a body.
            result = await runtime.execute_attempt(
                session, turn, prepared, ctx, attempt=1, signal=AttemptSignal(AttemptPlan())
            )
            if result.fatal_error:
                retained.append(result.fatal_error)
        except RuntimeError as exc:
            retained.append(exc)
    await runtime.close()
    await runtime.close()
    ctx.payloads.close()
    assert len(retained) == int(send)
    with pytest.raises(ValueError, match="released memoryview"):
        bytes(prepared.body.segments[1])


@pytest.mark.parametrize("failure", ["snapshot", "live", "recorded", "parameters"])
async def test_body_construction_failure_releases_partial_views(trial_context, failure):
    ctx = trial_context("executor", run=Run(name="partial-body"))
    mode = "snapshot" if failure == "snapshot" else "recorded" if failure == "recorded" else "live"
    first = await _turn(ctx, "first", "question", context_mode=mode)
    turns = [first]
    if failure in ("live", "recorded"):
        turns.append(await _turn(ctx, "second", "follow up", context_mode=mode))
    if failure == "snapshot":
        first.request_payload_ref = ctx.payloads.append(b"[]")
    ctx.payloads.seal()
    session = Session(turns=turns)
    session.link()
    settings = {"base_url": "http://127.0.0.1:1", "model": "test"}
    if failure == "parameters":
        settings["request_defaults"] = {"extra": "x" * 65536}
    runtime = HttpExecutorRuntime(OpenAIChatExecutor(), settings)
    with pytest.raises((ValueError, RuntimeError)) as retained:
        await runtime.prepare_attempt(session, turns[-1], {}, ctx, attempt=1)
    await runtime.close()
    ctx.payloads.close()
    assert retained.value.__traceback__ is not None


@pytest.mark.parametrize("live", [False, True])
async def test_cancelled_preparation_is_joined_before_mmap_close(trial_context, monkeypatch, live):
    import asyncio
    import threading
    from perf_benchmark.plugins.executor.openai_chat import request as runtime_module

    ctx = trial_context("executor", run=Run(name="cancel-prepare"))
    mode = "live" if live else "snapshot"
    first = await _turn(ctx, "first", "question", context_mode=mode)
    turns = [first]
    history = {}
    if live:
        first.succeed()
        history[first.id] = b'{"role":"assistant","content":"retained history"}'
        turns.append(await _turn(ctx, "second", "follow up", context_mode=mode))
    ctx.payloads.seal()
    session = Session(turns=turns)
    session.link()
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    original = runtime_module._build_body
    bodies, encoded = [], []

    def blocked(*args):
        loop.call_soon_threadsafe(entered.set)
        if not release.wait(5):
            raise TimeoutError("test did not release preparation")
        body = original(*args)
        bodies.append(body)
        encoded.append(b"".join(body.segments))
        return body

    monkeypatch.setattr(runtime_module, "_build_body", blocked)
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(), {"base_url": "http://127.0.0.1:1", "model": "test"}
    )
    preparing = asyncio.create_task(
        runtime.prepare_attempt(session, turns[-1], history, ctx, attempt=1)
    )
    await asyncio.wait_for(entered.wait(), 2)
    preparing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await preparing
    history.clear()
    closing = asyncio.create_task(runtime.close())
    try:
        await asyncio.sleep(0)
        closing.cancel()
        await asyncio.sleep(0)
        closing.cancel()
        await asyncio.sleep(0)
        assert not closing.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(closing, 3)
    await runtime.close()
    ctx.payloads.close()
    assert len(bodies) == 1
    if live:
        assert b"retained history" in encoded[0]
    with pytest.raises(RuntimeError, match="closed"):
        await runtime.prepare_attempt(session, turns[-1], {}, ctx, attempt=1)


async def test_runtime_keeps_first_close_error_and_releases_body(trial_context):
    ctx = trial_context("executor", run=Run(name="close-errors"))
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    session = Session(turns=[turn])
    session.link()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(), {"base_url": "http://127.0.0.1:1", "model": "test"}
    )
    prepared = await runtime.prepare_attempt(session, turn, {}, ctx, attempt=1)
    closed = []

    class Broken:
        def __init__(self, name):
            self.name = name

        async def close(self):
            closed.append(self.name)
            raise RuntimeError(self.name)

    runtime.transport = Broken("transport")
    runtime.decoder = Broken("decoder")
    with pytest.raises(RuntimeError, match="transport") as retained:
        await runtime.close()
    with pytest.raises(RuntimeError, match="transport"):
        await runtime.close()
    assert closed == ["transport", "decoder"]
    assert any("decoder" in note for note in retained.value.__notes__)
    ctx.payloads.close()
    with pytest.raises(ValueError, match="released memoryview"):
        bytes(prepared.body.segments[1])


async def test_multimodal_snapshot_preserves_protocol_content_without_copying_body(trial_context):
    ctx = trial_context("executor")
    content = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "describe"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                    {"type": "input_audio", "input_audio": {"data": "AAAA", "format": "wav"}},
                ],
            }
        ]
    }
    turn = Turn(
        request_payload_ref=ctx.payloads.append(json.dumps(content).encode()),
        requested_output_tokens=3,
    )
    ctx.payloads.seal()
    runtime = HttpExecutorRuntime(
        OpenAIChatExecutor(), {"base_url": "http://unused", "model": "test"}
    )
    try:
        prepared = await runtime.prepare_attempt(Session(turns=[turn]), turn, {}, ctx, 1)
        assert isinstance(prepared.body.segments[1], memoryview)
        assert json.loads(b"".join(prepared.body.segments))["messages"] == content["messages"]
    finally:
        await runtime.close()
        ctx.payloads.close()
