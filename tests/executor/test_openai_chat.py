import json

from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.plugins.builtin.executor.openai_chat import OpenAIChatExecutor
from perf_benchmark.plugins.builtin.executor.openai_chat.runtime import OpenAIChatRuntime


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


async def test_openai_stream_records_usage_without_chunk_history(tmp_path, stage_context) -> None:
    received = {}

    async def complete(request):
        received.update(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for event in (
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
    turn = Turn(
        request_messages=[{"role": "user", "content": "question"}],
        reference_output_tokens=3,
    )
    session = Session(turns=[turn])
    session.link()
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
    try:
        await runtime.prepare(run, ctx)
        messages = await runtime.execute_turn(session, turn, ctx)
    finally:
        await runtime.close()
        await server.close()

    assert received["stream_options"] == {"include_usage": True}
    assert messages[0]["content"] == "hello world"
    assert turn.usage == {
        "prompt_tokens": 7, "completion_tokens": 3,
        "total_tokens": 10, "cached_tokens": 2,
    }
    assert turn.measurements["chunk_count"] == 2
    assert "output_chunk_offsets_ns" not in turn.measurements


async def test_openai_stream_accepts_ollama_reasoning_delta(stage_context) -> None:
    async def complete(request):
        await request.json()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            b'data: {"choices":[{"delta":{"role":"assistant",'
            b'"content":"","reasoning":"thinking"}}]}\n\n'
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
    turn = Turn(
        request_messages=[{"role": "user", "content": "question"}],
        reference_output_tokens=3,
    )
    session = Session(turns=[turn])
    session.link()
    run = Run(name="runtime")
    ctx = stage_context("executor", run=run).run
    try:
        await runtime.prepare(run, ctx)
        messages = await runtime.execute_turn(session, turn, ctx)
    finally:
        await runtime.close()
        await server.close()

    assert messages == [{
        "role": "assistant", "content": "", "reasoning_content": "thinking",
    }]
    assert turn.measurements["chunk_count"] == 1
