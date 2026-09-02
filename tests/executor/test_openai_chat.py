import json

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.core.models import ContextMode, Run, Session, Turn
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor
from perf_benchmark.plugins.executor.openai_chat.runtime import OpenAIChatRuntime
from perf_benchmark.plugins.executor.openai_chat.sse import CHUNK_FACT_BATCH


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
        context_mode=context_mode,
    )


async def _execute(runtime, session, turn, ctx, live_history=None):
    prepared = await runtime.prepare_turn(
        session, turn, live_history if live_history is not None else {}, ctx
    )
    return await runtime.execute_turn(session, turn, prepared, ctx)


async def test_executor_binds_unprepared_runtime(stage_context) -> None:
    run = Run(name="executor")
    factory = await OpenAIChatExecutor().bind(
        run, stage_context("executor", {
            "base_url": "http://127.0.0.1:11434", "model": "qwen",
        }, run),
    )
    trial = stage_context("executor", run=run).run.trial
    runtime = await factory.create(
        trial,
        stage_context("executor", run=run).run.for_trial(run, trial),
    )
    assert runtime.model == "qwen"


async def test_prepared_body_uses_read_only_mmap_segment(stage_context) -> None:
    run = Run(name="mmap-body")
    ctx = stage_context("executor", run=run).run
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    session = Session(turns=[turn])
    session.link()
    runtime = OpenAIChatRuntime({
        "base_url": "http://127.0.0.1:1", "model": "debug",
    })

    prepared = await runtime.prepare_turn(session, turn, {}, ctx)

    mmap_segment = prepared.body.segments[1]
    assert isinstance(mmap_segment, memoryview)
    assert mmap_segment.readonly
    assert b"question" in bytes(mmap_segment)
    mmap_segment.release()


async def test_openai_stream_records_usage_without_retaining_final_body(
    stage_context,
) -> None:
    received = {}

    async def complete(request):
        received.update(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for event in (
            {"choices": [{"delta": {
                "content": "",
                "reasoning": "thinking",
            }}]},
            {"choices": [{"delta": {"content": "hello "}}]},
            {"choices": [{"delta": {"content": "world"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {
                "prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10,
                "prompt_tokens_details": {"cached_tokens": 2},
            }},
        ):
            await response.write(f"data: {json.dumps(event)}\n\n".encode())
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = OpenAIChatRuntime({
        "base_url": str(server.make_url("")).rstrip("/"), "model": "debug",
    })
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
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
    assert result.output_chars == len("hello worldthinking")
    assert turn.usage == {
        "prompt_tokens": 7, "completion_tokens": 3,
        "total_tokens": 10, "cached_tokens": 2,
    }
    assert turn.measurements.request.chunk_count == 3
    started_ns = turn.measurements.request.started_ns
    first_output_ns = turn.measurements.request.first_output_ns
    assert started_ns is not None and first_output_ns is not None
    assert started_ns <= first_output_ns
    assert not hasattr(turn, "response_messages")


async def test_openai_stream_batches_chunk_measurement_facts(
    stage_context,
) -> None:
    async def complete(request):
        await request.json()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for _ in range(CHUNK_FACT_BATCH + 1):
            await response.write(
                b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n'
            )
        await response.write(b"data: [DONE]\n\n")
        return response

    class Recorder:
        def __init__(self):
            self.facts = []

        async def record(self, fact):
            self.facts.append(fact)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = OpenAIChatRuntime({
        "base_url": str(server.make_url("")).rstrip("/"), "model": "debug",
    })
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
    recorder = Recorder()
    ctx.measurements = recorder
    turn = await _turn(ctx, "turn", "question")
    ctx.payloads.seal()
    turn.reference_output_tokens = CHUNK_FACT_BATCH + 1
    session = Session(turns=[turn])
    session.link()
    try:
        await runtime.prepare(run, ctx)
        await _execute(runtime, session, turn, ctx)
    finally:
        await runtime.close()
        await server.close()

    batches = [fact for fact in recorder.facts if fact.kind == "stream.chunks"]
    assert [len(fact.data["samples"]) for fact in batches] == [64, 1]
    assert sum(len(fact.data["samples"]) for fact in batches) == (
        turn.measurements.request.chunk_count
    )
    assert batches[0].data["samples"][0][0] == 1
    assert batches[1].data["samples"][0][0] == 65


async def test_openai_stream_retains_only_required_multiturn_history(
    stage_context,
) -> None:
    requests = []

    async def complete(request):
        requests.append(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            b'data: {"choices":[{"delta":{"content":"answer"}}]}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = OpenAIChatRuntime({
        "base_url": str(server.make_url("")).rstrip("/"), "model": "debug",
    })
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
    first = await _turn(ctx, "turn-1", "first", context_mode="live")
    second = await _turn(ctx, "turn-2", "second", context_mode="live")
    ctx.payloads.seal()
    session = Session(id="session", turns=[first, second])
    session.link()
    try:
        await runtime.prepare(run, ctx)
        live_history = {}
        first_result = await _execute(
            runtime, session, first, ctx, live_history
        )
        first.succeed()
        live_history[first.id] = first_result.continuation_payload
        second_result = await _execute(
            runtime, session, second, ctx, live_history
        )
    finally:
        await runtime.close()
        await server.close()

    assert first_result.continuation_payload == (
        b'{"role":"assistant","content":"answer"}'
    )
    assert second_result.continuation_payload is None
    assert requests[1]["messages"] == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "second"},
    ]


async def test_recorded_multiturn_uses_dataset_answer_not_measured_answer(
    stage_context,
) -> None:
    requests = []

    async def complete(request):
        requests.append(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            b'data: {"choices":[{"delta":{"content":"measured answer"}}]}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = OpenAIChatRuntime({
        "base_url": str(server.make_url("")).rstrip("/"), "model": "debug",
    })
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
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


async def test_openai_chat_rejects_non_chat_input(stage_context) -> None:
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
    turn = await _turn(ctx, "turn", "input")
    ctx.payloads.seal()
    turn.input_kind = "embedding"
    session = Session(turns=[turn])
    session.link()
    runtime = OpenAIChatRuntime({"base_url": "http://127.0.0.1:1", "model": "debug"})
    try:
        with pytest.raises(TypeError, match="requires chat input"):
            await _execute(runtime, session, turn, ctx)
    finally:
        await runtime.close()


async def test_openai_non_streaming_parses_response_in_request_memory(
    stage_context,
) -> None:
    received = {}

    async def complete(request):
        received.update(await request.json())
        return web.json_response({
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "non-stream answer",
                },
                "finish_reason": "stop",
            }],
            "usage": {
                "prompt_tokens": 4,
                "completion_tokens": 3,
                "total_tokens": 7,
            },
        })

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = OpenAIChatRuntime({
        "base_url": str(server.make_url("")).rstrip("/"),
        "model": "debug",
        "stream": False,
    })
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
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
    assert result.output_chars == len("non-stream answer")
    assert turn.usage == {
        "prompt_tokens": 4,
        "completion_tokens": 3,
        "total_tokens": 7,
    }
    assert turn.measurements.request.chunk_count == 1
