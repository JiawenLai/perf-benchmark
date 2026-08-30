import json
import sys

from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.plugins.builtin.executor.openai_chat import OpenAIChatExecutor
from perf_benchmark.plugins.builtin.executor.openai_chat.runtime import OpenAIChatRuntime
from perf_benchmark.runtime.cancellation import CancellationToken


async def test_executor_factory_is_lazy(stage_context) -> None:
    module = "perf_benchmark.plugins.builtin.executor.openai_chat.runtime"
    sys.modules.pop(module, None)

    run = Run(name="lazy")
    factory = await OpenAIChatExecutor().bind(run, stage_context("executor", {
        "base_url": "http://127.0.0.1:11434",
        "model": "qwen3.5:0.8b",
    }, run))

    assert module not in sys.modules
    runtime = factory()
    assert module in sys.modules
    assert runtime.model == "qwen3.5:0.8b"


async def test_openai_stream_request_and_measurements(tmp_path) -> None:
    received = {}

    async def complete(request):
        received.update(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        events = [
            {
                "id": "c1",
                "model": "debug",
                "choices": [{"delta": {"role": "assistant"}}],
            },
            {
                "id": "c1",
                "model": "debug",
                "choices": [{"delta": {"content": "hello "}}],
            },
            {
                "id": "c1",
                "model": "debug",
                "choices": [{
                    "delta": {"content": "world"},
                    "finish_reason": "stop",
                }],
            },
            {
                "id": "c1",
                "model": "debug",
                "choices": [],
                "usage": {
                    "prompt_tokens": 7,
                    "completion_tokens": 3,
                    "total_tokens": 10,
                    "prompt_tokens_details": {"cached_tokens": 2},
                },
            },
        ]
        for event in events:
            await response.write(f"data: {json.dumps(event)}\n\n".encode())
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = OpenAIChatRuntime({
        "base_url": str(server.make_url("")).rstrip("/"),
        "model": "debug",
        "request_defaults": {"think": False},
    })
    turn = Turn(
        request={"messages": [{"role": "user", "content": "question"}]},
        metadata={"reference_output_tokens": 3},
    )
    session = Session(turns=[turn])
    run = Run(name="runtime", trials=[Trial(sessions=[session])])
    run.link()
    dispatcher = EventDispatcher(run, HookRegistry(), {}, HookContext(run.id, run.name, tmp_path))
    context = RunContext(run.name, {}, tmp_path, dispatcher, CancellationToken())
    turn.start()

    await runtime.prepare(run, context)
    result = await runtime.execute_turn(session, turn, context)
    turn.succeed(result)
    await runtime.close()
    await server.close()

    assert received["max_tokens"] == 3
    assert received["stream"] is True
    assert received["stream_options"] == {"include_usage": True}
    assert result["choices"][0]["message"]["content"] == "hello world"
    assert turn.measurements["prompt_tokens"] == 7
    assert turn.measurements["completion_tokens"] == 3
    assert turn.measurements["cached_tokens"] == 2
    assert len(turn.measurements["output_chunk_offsets_ns"]) == 2


async def test_runtime_builds_multiturn_history(tmp_path) -> None:
    received = {}

    async def complete(request):
        received.update(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            b'data: {"choices":[{"delta":{"content":"second"},'
            b'"finish_reason":"stop"}]}\n\n'
        )
        await response.write(
            b'data: {"choices":[],"usage":{"prompt_tokens":9,'
            b'"completion_tokens":1}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    runtime = OpenAIChatRuntime({
        "base_url": str(server.make_url("")).rstrip("/"),
        "model": "m",
    })
    first = Turn(
        request={"messages": [{"role": "user", "content": "first"}]},
        response={
            "choices": [{
                "message": {"role": "assistant", "content": "answer"}
            }]
        },
        status="succeeded",
    )
    second = Turn(
        request={"messages": [{"role": "user", "content": "second"}]},
        metadata={"reference_output_tokens": 1},
    )
    session = Session(turns=[first, second])
    run = Run(name="history", trials=[Trial(sessions=[session])])
    dispatcher = EventDispatcher(run, HookRegistry(), {}, HookContext(run.id, run.name, tmp_path))
    context = RunContext(run.name, {}, tmp_path, dispatcher, CancellationToken())

    await runtime.prepare(run, context)
    await runtime.execute_turn(session, second, context)
    await runtime.close()
    await server.close()

    assert received["messages"] == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "second"},
    ]
