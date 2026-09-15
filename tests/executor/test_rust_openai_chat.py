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
from perf_benchmark.runtime.request import PreparedBody


@pytest.mark.parametrize("stream", [True, False])
async def test_rust_process_runs_real_http_and_preserves_native_timestamps(trial_context, stream):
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
        from perf_benchmark.runtime.rust_executor import RustWorkerError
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
                    with pytest.raises(RustWorkerError):
                        await asyncio.wait_for(task, 3)
                else:
                    result = await asyncio.wait_for(task, 3)
                    assert result.status == "cancelled"
                    await runtime.worker.reader
                assert ctx.cancellation.is_cancelled()
                with pytest.raises(RustWorkerError):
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

@pytest.mark.parametrize("tail,error", [
    (b'data: [DONE]\n\n', None), (b'', 'IncompleteResponse'),
    (b'data: [DONE]', 'IncompleteResponse'), (b'data: [DONE]\n', 'IncompleteResponse'),
    (b'data: {secret}\n\n', 'ProtocolError'),
    (b'data: {"error":{"message":"secret"}}\n\n', 'ProtocolError'),
    (b'data: {} garbage\n\n', 'ProtocolError'),
    (b'data: ' + b'x' * (1024 * 1024) + b'\n\n', 'ProtocolError'),
], ids=['done', 'eof', 'partial-done', 'partial-line', 'invalid-json', 'error', 'trailing-json', 'oversized'])
async def test_stream_completion_and_failure_preserve_partial_facts(tail, error):
    from pathlib import Path
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime.rust_executor import RustProcess
    from perf_benchmark.runtime.cancellation import CancellationToken

    async def complete(request):
        await request.read()
        return web.Response(body=b'data: {"choices":[{"delta":{"content":"ok"}}],"usage":{"completion_tokens":2}}\n\n' + tail)

    app = web.Application()
    app.router.add_post('/', complete)
    async with TestServer(app) as server:
        worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
        await worker.open()
        try:
            value = await worker.command(dict(kind='request', url=str(server.make_url('/')), method='POST',
                connection_scope='trial', body_length=0, stream=True, timeout=2))
            assert value['status'] == ('failed' if error else 'succeeded')
            assert value['error'] == error
            assert value['usage']['completion_tokens'] == 2
            assert len(value['samples']) == 1
            assert value['output_chars'] == 2
            assert value['started_ns'] <= value['samples'][0][1] <= value['completed_ns']
        finally:
            await worker.close()


@pytest.mark.parametrize('verify', [False, True])
async def test_https_certificate_verification(tmp_path, verify):
    import ssl
    import subprocess
    from pathlib import Path
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime.rust_executor import RustProcess
    from perf_benchmark.runtime.cancellation import CancellationToken

    key, cert = tmp_path / 'key.pem', tmp_path / 'cert.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-subj', '/CN=localhost', '-keyout', str(key), '-out', str(cert)],
                   check=True, capture_output=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)

    async def complete(request):
        await request.read()
        return web.json_response({'choices': [{'message': {'content': 'ok'}}]})

    app = web.Application()
    app.router.add_post('/', complete)
    server = TestServer(app, scheme='https')
    await server.start_server(ssl=tls)
    worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
    await worker.open()
    try:
        value = await worker.command(dict(kind='request', url=str(server.make_url('/')), method='POST',
            connection_scope='trial', body_length=0, stream=False, timeout=2, verify_ssl=verify))
        assert value['status'] == ('failed' if verify else 'succeeded')
        assert value['error_origin'] == ('transport' if verify else None)
    finally:
        await worker.close()
        await server.close()

async def test_partial_ipc_frame_survives_another_attempt_finishing():
    from pathlib import Path
    import struct
    import orjson
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime.rust_executor import RustProcess
    from perf_benchmark.runtime.cancellation import CancellationToken

    entered, release = asyncio.Event(), asyncio.Event()

    async def complete(request):
        await request.read()
        entered.set()
        await release.wait()
        return web.json_response({'choices': [{'message': {'content': 'ok'}}]})

    app = web.Application()
    app.router.add_post('/', complete)
    async with TestServer(app) as server:
        worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
        await worker.open()
        try:
            request = asyncio.create_task(worker.command(dict(kind='request', url=str(server.make_url('/')),
                method='POST', connection_scope='trial', body_length=0, stream=False, timeout=2)))
            await asyncio.wait_for(entered.wait(), 2)
            reply = asyncio.get_running_loop().create_future()
            worker.pending[1000] = reply
            data = orjson.dumps({'kind': 'hello', 'id': 1000})
            writer = worker.process.stdin
            writer.write(struct.pack('!I', len(data)) + data[:4])
            await writer.drain()
            await asyncio.sleep(.03)
            release.set()
            assert (await asyncio.wait_for(request, 2))['status'] == 'succeeded'
            await asyncio.sleep(.03)
            writer.write(data[4:])
            await writer.drain()
            assert (await asyncio.wait_for(reply, 2))['kind'] == 'hello'
        finally:
            release.set()
            await worker.close()

async def test_stdout_backpressure_does_not_block_cancellation(monkeypatch):
    from pathlib import Path
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime import rust_executor
    from perf_benchmark.runtime.cancellation import CancellationToken

    hold_entered, release_server, read_results = asyncio.Event(), asyncio.Event(), asyncio.Event()
    held_transports = []
    sample = b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n'

    async def complete(request):
        await request.read()
        if request.query.get('hold'):
            held_transports.append(request.transport)
            hold_entered.set()
            await release_server.wait()
            return web.Response()
        return web.Response(body=sample * 5000 + b'data: [DONE]\n\n')

    app = web.Application()
    app.router.add_post('/', complete)
    async with TestServer(app) as server:
        worker = rust_executor.RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
        await worker.open()
        original_frame = rust_executor._frame

        async def gated(reader):
            await read_results.wait()
            return await original_frame(reader)

        monkeypatch.setattr(rust_executor, '_frame', gated)
        command = dict(kind='request', method='POST', connection_scope='request', body_length=0,
                       stream=True, timeout=5)
        held = asyncio.create_task(worker.command({**command, 'url': str(server.make_url('/?hold=1'))}))
        await asyncio.wait_for(hold_entered.wait(), 2)
        held_id = max(worker.pending)
        tasks = [asyncio.create_task(worker.command({**command, 'url': str(server.make_url('/'))}))
                 for _ in range(20)]
        try:
            await asyncio.sleep(.2)
            assert worker.pending
            await asyncio.wait_for(worker._control({'kind': 'cancel', 'id': held_id}), 1)
            async with asyncio.timeout(2):
                while not held_transports[0].is_closing():
                    await asyncio.sleep(.01)
            read_results.set()
            assert (await asyncio.wait_for(held, 2))['status'] == 'cancelled'
            outcomes = await asyncio.wait_for(asyncio.gather(*tasks), 5)
            assert all(v['status'] == 'succeeded' and len(v['samples']) == 5000 for v in outcomes)
            assert not worker.pending
        finally:
            read_results.set()
            release_server.set()
            await asyncio.gather(held, *tasks, return_exceptions=True)
            await worker.close()


@pytest.mark.parametrize('fragment', [1, 17, 65536])
async def test_control_counts_business_events_across_fragmented_uploads(fragment):
    await _check_native_control(fragment, {'after_outputs': 2})


async def test_control_timer_begins_at_first_output():
    await _check_native_control(65536, {'after_first_output_ms': 20})


async def _check_native_control(fragment, plan):
    from pathlib import Path
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime.rust_executor import RustProcess
    from perf_benchmark.runtime.cancellation import CancellationToken

    release = asyncio.Event()
    async def complete(request):
        await request.read()
        response = web.StreamResponse()
        await response.prepare(request)
        # Longer than the configured timer: no business output has arrived yet.
        await response.write(b'data: {"usage":{"completion_tokens":100}}\n\n')
        await asyncio.sleep(.06)
        body = b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n' * 2
        for offset in range(0, len(body), fragment):
            await response.write(body[offset:offset + fragment])
            await asyncio.sleep(0)
        await release.wait()
        return response

    app = web.Application()
    app.router.add_post('/', complete)
    async with TestServer(app) as server:
        worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
        await worker.open()
        try:
            result = await worker.command(dict(kind='request', url=str(server.make_url('/')),
                method='POST', connection_scope='trial', body_length=0, stream=True,
                timeout=2, plan=plan))
            assert result['status'] == 'cancelled'
            assert result['error_origin'] == 'scenario'
            assert len(result['samples']) == 2
            assert result['usage']['completion_tokens'] == 100
            first = result['samples'][0][1]
            assert first - result['started_ns'] >= 50_000_000
            expected = result['samples'][-1][1] if 'after_outputs' in plan else first + 20_000_000
            assert result['trigger_ns'] == expected
            assert expected <= result['decision_ns'] <= result['applied_ns']
        finally:
            release.set()
            await worker.close()


@pytest.mark.parametrize('action', ['cancel', 'fail'])
async def test_external_signal_preserves_cause_and_partial_output(trial_context, action):
    from tests.executor.test_openai_chat import _attempt_input, _runtime, _turn

    entered, release = asyncio.Event(), asyncio.Event()
    async def complete(request):
        await request.read()
        response = web.StreamResponse()
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
        entered.set()
        await release.wait()
        return response

    app = web.Application()
    app.router.add_post('/v1/chat/completions', complete)
    async with TestServer(app) as server:
        ctx = trial_context('executor')
        turn = await _turn(ctx, 'turn', 'hello')
        ctx.payloads.seal()
        runtime = _runtime({'base_url': str(server.make_url('')), 'model': 'test'}, ctx)
        signal = AttemptSignal(AttemptPlan())
        try:
            await runtime.prepare()
            prepared = await runtime.prepare_attempt(_attempt_input(Session(turns=[turn]), turn, ctx))
            running = asyncio.create_task(runtime.execute_attempt(prepared, signal))
            await asyncio.wait_for(entered.wait(), 2)
            # Allow the first response bytes to arrive before externally stopping.
            await asyncio.sleep(.03)
            trigger = perf_counter_ns()
            await asyncio.to_thread(signal.trigger, 'operator stop', trigger, action=action)
            signal.trigger('duplicate ignored', action=action)
            result = await asyncio.wait_for(running, 2)
            assert result.status == ('failed' if action == 'fail' else 'cancelled')
            assert result.error == 'operator stop' and result.error_origin == 'client'
            assert result.retryable == (action == 'fail')
            assert result.request.output_chars == 7
            assert result.trigger_ns == trigger
            assert trigger <= result.decision_ns <= result.applied_ns
            signal.trigger('closed ignored', action=action)
            assert signal.reason == 'operator stop'
        finally:
            release.set()
            await runtime.close()
            await ctx.events.close()


async def test_native_started_is_delivered_once_before_result():
    from pathlib import Path
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime.rust_executor import RustProcess
    from perf_benchmark.runtime.cancellation import CancellationToken

    async def complete(request):
        await request.read()
        return web.json_response({'choices': [{'message': {'content': 'ok'}}]})

    app = web.Application()
    app.router.add_post('/', complete)
    async with TestServer(app) as server:
        worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
        await worker.open()
        notifications = []
        try:
            result = await worker.command(dict(kind='request', url=str(server.make_url('/')),
                method='POST', connection_scope='trial', body_length=0, timeout=2, notify_start=True), on_started=notifications.append)
            assert notifications == [result['started_ns']]
            assert result['status'] == 'succeeded'
            assert result['started_ns'] <= result['completed_ns']
            assert not worker.starts and not worker.pending
        finally:
            await worker.close()


@pytest.mark.parametrize('command', [{'kind': 'unknown'}, {'kind': 'request', 'body_length': -1}])
async def test_invalid_ipc_stops_run_and_settles_waiters(command):
    from pathlib import Path
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime.rust_executor import RustProcess, RustWorkerError
    from perf_benchmark.runtime.cancellation import CancellationToken

    token = CancellationToken()
    worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), token)
    await worker.open()
    with pytest.raises(RustWorkerError):
        await asyncio.wait_for(worker.command(command), 2)
    assert token.is_cancelled()
    assert not worker.pending and not worker.starts
    with pytest.raises(RustWorkerError):
        await worker.close()
    assert worker.process.returncode != 0
    assert not Path(worker.directory.name).exists()


async def test_cancel_arriving_before_request_does_not_emit_started():
    from pathlib import Path
    from perf_benchmark.plugins.executor import openai_chat
    from perf_benchmark.runtime.rust_executor import RustProcess
    from perf_benchmark.runtime.cancellation import CancellationToken

    worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
    await worker.open()
    starts = []
    try:
        # The independent control socket can run ahead of the request/body pipe.
        await worker._control({'kind': 'cancel', 'id': worker.sequence + 1})
        await asyncio.sleep(.02)
        result = await worker.command(dict(kind='request', url='http://127.0.0.1:1',
            method='POST', connection_scope='trial', body_length=0, timeout=2,
            notify_start=True), on_started=starts.append)
        assert result['status'] == 'cancelled'
        assert result['started_ns'] is None and not starts
        assert result['samples'] == []
    finally:
        await worker.close()
