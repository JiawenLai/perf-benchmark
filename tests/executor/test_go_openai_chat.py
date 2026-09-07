"""The production OpenAI executor crosses a real process and HTTP boundary."""
import asyncio
from time import perf_counter_ns

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.runtime.http import PreparedBody


@pytest.mark.parametrize("stream", [True, False])
async def test_go_process_runs_real_http_and_preserves_native_timestamps(trial_context, stream):
    received = []
    async def complete(request):
        received.append(await request.json())
        if not stream:
            return web.json_response({"choices": [{"message": {"content": "你好"}}],
                                      "usage": {"completion_tokens": 2}})
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b': keepalive\r\n\r\n')
        await asyncio.sleep(.01)
        await response.write('data: {"choices":[{"delta":{"content":"你好"}}]}\r\n\r\n'.encode())
        await response.write(b'data: {"usage":{"completion_tokens":2}}\n\ndata: [DONE]\n\n')
        return response
    app = web.Application()
    app.router.add_post('/v1/chat/completions', complete)
    async with TestServer(app) as server:
        ctx = trial_context("executor")
        payload = ctx.payloads.append(b'{"messages":[{"role":"user","content":"hi"}]}')
        ctx.payloads.seal()
        turn = Turn(id="turn", request_payload_ref=payload, requested_output_tokens=2)
        session = Session(id="session", turns=[turn])
        plugin = OpenAIChatExecutor(validate({"base_url": str(server.make_url("")), "model": "test", "stream": stream}))
        runtime = await plugin.create_runtime(ExecutorTrial("trial"), ctx)
        before = perf_counter_ns()
        try:
            await runtime.prepare()
            prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
            result = await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
        finally:
            await runtime.close()
            await ctx.events.close()
        after = perf_counter_ns()
    assert result.status == "succeeded", result
    assert result.request.started_ns is not None and result.request.response_completed_ns is not None
    assert before <= result.request.started_ns <= result.request.response_completed_ns <= after
    assert result.request.output_chars == 2
    assert result.usage == {"completion_tokens": 2}
    assert result.continuation_payload is None
    assert result.request.output_event_count == (1 if stream else 0)
    assert received[0]["messages"] == [{"role": "user", "content": "hi"}]
    assert runtime.worker.process is not None
    assert runtime.worker.process.returncode == 0
    assert runtime.worker.pending == {}


@pytest.mark.parametrize("mode", ["repeat_cancel", "worker_exit", "worker_kill"])
async def test_pending_attempt_settles_before_releasing_body(trial_context, mode):
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold(request):
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"prefix"}}]}\n\n')
        entered.set()
        await release.wait()
        return response

    app = web.Application()
    app.router.add_post('/v1/chat/completions', hold)
    async with TestServer(app) as server:
        ctx = trial_context("executor")
        payload = ctx.payloads.append(b'{"messages":[{"role":"user","content":"hi"}]}')
        ctx.payloads.seal()
        turn = Turn(id="turn", request_payload_ref=payload, requested_output_tokens=2)
        session = Session(id="session", turns=[turn])
        plugin = OpenAIChatExecutor(validate({"base_url": str(server.make_url("")), "model": "test"}))
        runtime = await plugin.create_runtime(ExecutorTrial("trial"), ctx)
        await runtime.prepare()
        prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
        assert runtime.worker.process is not None and runtime.worker.process.stdin is not None
        assert runtime.worker.reader is not None and isinstance(prepared.body, PreparedBody)
        task = asyncio.create_task(runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan())))
        await asyncio.wait_for(entered.wait(), 3)
        from perf_benchmark.runtime.go_executor import GoWorkerError
        try:
            if mode == "repeat_cancel":
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                result = await asyncio.wait_for(task, 3)
                assert result.status == "cancelled"
                assert result.request.output_chars in (0, len("prefix"))
                await runtime.close()
            else:
                if mode == "worker_kill":
                    runtime.worker.process.kill()
                else:
                    runtime.worker.process.stdin.close()
                if mode == "worker_kill":
                    with pytest.raises(GoWorkerError):
                        await asyncio.wait_for(task, 3)
                else:
                    result = await asyncio.wait_for(task, 3)
                    assert result.status == "cancelled"
                    await runtime.worker.reader
                assert ctx.cancellation.is_cancelled()
                with pytest.raises(GoWorkerError):
                    await runtime.close()
            assert runtime.worker.pending == {}
            assert runtime.worker.process.returncode is not None
            with pytest.raises(ValueError, match="released memoryview"):
                bytes(prepared.body.segments[1])
            ctx.payloads.close()
        finally:
            release.set()
            await ctx.events.close()


async def test_cancel_during_ipc_backpressure_keeps_mmap_owned(trial_context, monkeypatch):
    import os
    import signal

    ctx = trial_context("executor")
    payload = ctx.payloads.append(b'{"messages":[{"role":"user","content":"' + b'x' * (4 * 1024 * 1024) + b'"}]}')
    ctx.payloads.seal()
    turn = Turn(id="turn", request_payload_ref=payload, requested_output_tokens=2)
    session = Session(id="session", turns=[turn])
    plugin = OpenAIChatExecutor(validate({"base_url": "http://127.0.0.1:1", "model": "test"}))
    runtime = await plugin.create_runtime(ExecutorTrial("trial"), ctx)
    await runtime.prepare()
    worker = runtime.worker
    assert worker.process is not None
    prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
    assert isinstance(prepared.body, PreparedBody)
    sent = asyncio.Event()
    control = worker._control

    async def observed(value):
        await control(value)
        if value["kind"] == "cancel":
            sent.set()

    monkeypatch.setattr(worker, "_control", observed)
    os.kill(worker.process.pid, signal.SIGSTOP)
    try:
        task = asyncio.create_task(runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan())))
        while not worker.pending:
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.wait_for(sent.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert len(prepared.body.segments[1]) > 4 * 1024 * 1024
    finally:
        os.kill(worker.process.pid, signal.SIGCONT)
    try:
        result = await asyncio.wait_for(task, 5)
        assert result.status == "cancelled"
        assert worker.pending == {}
    finally:
        await runtime.close()
        ctx.payloads.close()
        await ctx.events.close()


@pytest.mark.parametrize("scope,expected", [("session", 2), ("request", 6), ("trial", 1)])
async def test_connection_scope_across_turns_retries_and_sessions(trial_context, scope, expected):
    connections = []

    async def complete(request):
        await request.read()
        connections.append(request.transport)
        return web.json_response({"choices": [{"message": {"content": "ok"}}]})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        ctx = trial_context("executor")
        payload = ctx.payloads.append(b'{"messages":[{"role":"user","content":"hi"}]}')
        ctx.payloads.seal()
        plugin = OpenAIChatExecutor(validate({
            "base_url": str(server.make_url("")), "model": "test",
            "stream": False, "connection_scope": scope,
        }))
        runtime = await plugin.create_runtime(ExecutorTrial("trial"), ctx)
        try:
            await runtime.prepare()
            for session_id in ("one", "two"):
                turns = [Turn(id=f"{session_id}-{n}", ordinal=n, request_payload_ref=payload, requested_output_tokens=2) for n in range(2)]
                session = Session(id=session_id, turns=turns)
                for turn, attempt in ((turns[0], 1), (turns[0], 2), (turns[1], 1)):
                    prepared = await runtime.prepare_attempt(AttemptInput.capture(
                        session, turn, {}, attempt=attempt, payloads=ctx.payloads,
                    ))
                    result = await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
                    assert result.status == "succeeded", result
                await runtime.close_session(session.id)
            assert len(set(connections)) == expected
            if scope == "session":
                assert connections[0] is connections[1] is connections[2]
                assert connections[3] is connections[4] is connections[5]
                for _ in range(100):
                    if all(conn.is_closing() for conn in connections):
                        break
                    await asyncio.sleep(.001)
                assert all(conn.is_closing() for conn in connections)
        finally:
            await runtime.close()
            await ctx.events.close()


@pytest.mark.parametrize("settings", [
    {"connection_scope": "turn"}, {"connection_scope": None},
    {"verify_ssl": "false"}, {"base_url": "ftp://localhost"},
    {"base_url": "localhost:8000"},
])
def test_invalid_http_settings_fail_at_configuration(settings):
    with pytest.raises((ValueError, TypeError)):
        validate({"base_url": "http://localhost", "model": "test", **settings})
