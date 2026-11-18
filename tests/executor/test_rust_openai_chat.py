"""The production OpenAI executor uses an in-process Rust extension and real HTTP."""
import asyncio
from time import perf_counter_ns

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.context import ExecutorContext
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.runtime.http.request import PreparedBody
from perf_benchmark import _native
from tests.runtime.native_support import Events, command, request as _request


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("capture_frames", [False, True])
async def test_rust_extension_runs_real_http_and_preserves_native_timestamps(trial_context, stream, capture_frames):
    received = []
    async def complete(request):
        received.append(await request.json())
        if not stream:
            return web.json_response({"choices": [{"message": {"content": "你好"}}],
                                      "usage": {"completion_tokens": 2}})
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b': keepalive\r\n\r\ndata: {"choices":[{"delta":{"role":"assistant"}}]}\r\n\r\n')
        await asyncio.sleep(.01)
        await response.write(('data: {"choices":[{"delta":{"content":"你好"}}]}\r\n\r\n'
                              'data: {"usage":{"completion_tokens":2}}\n\n').encode())
        await asyncio.sleep(.01)
        await response.write(b'data: [DONE]\n\n')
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
        runtime = await plugin.create_runtime(
            ExecutorTrial("trial"), ExecutorContext(ctx.cancellation, capture_response_frames=capture_frames)
        )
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
    assert runtime.native.closed
    assert runtime.native.active_count == 0
    frames = result.trace.response_frame_ns
    if capture_frames:
        assert result.trace.response_frame_usage == {"completion_tokens": 2}
        with pytest.raises(TypeError):
            result.trace.response_frame_usage["completion_tokens"] = 99
    else:
        assert result.trace.response_frame_usage is None
    if capture_frames and stream:
        role, content, usage = frames
        assert result.request.started_ns <= role <= content == usage <= result.request.response_completed_ns
        assert content == result.request.first_output_ns == result.request.last_output_ns
    elif capture_frames:
        assert frames == (result.request.response_completed_ns,)
        assert result.request.first_output_ns is None
    else:
        assert frames is None
    if stream:
        # Native storage survives Trial/body cleanup and exposes no mutation API.
        samples = result.trace.samples
        assert samples[0] == samples[-1]
        assert samples[:] == (samples[0],)
        assert samples[::-1] == samples[:]
        with pytest.raises(TypeError):
            samples[0] = (9, 9, 9)
        with pytest.raises(IndexError):
            samples[len(samples)]
        with pytest.raises(IndexError):
            samples[-len(samples) - 1]
        with pytest.raises(ValueError):
            samples[::0]


@pytest.mark.parametrize("mode", ["repeat_cancel", "trial_close"])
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
        runtime = await plugin.create_runtime(ExecutorTrial("trial"), ExecutorContext(ctx.cancellation))
        await runtime.prepare()
        prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
        assert isinstance(prepared.body, PreparedBody)
        task = asyncio.create_task(runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan())))
        await asyncio.wait_for(entered.wait(), 3)
        try:
            if mode == "repeat_cancel":
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
            else:
                await runtime.close()
            result = await asyncio.wait_for(task, 3)
            assert result.status == "cancelled"
            assert result.request.output_chars in (0, len("prefix"))
            await runtime.close()
            assert runtime.native.active_count == 0
            with pytest.raises(ValueError, match="released memoryview"):
                bytes(prepared.body.segments[1])
            ctx.payloads.close()
        finally:
            release.set()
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
        runtime = await plugin.create_runtime(ExecutorTrial("trial"), ExecutorContext(ctx.cancellation))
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

    async def complete(request):
        await request.read()
        return web.Response(body=b'data: {"choices":[{"delta":{"content":"ok"}}],"usage":{"completion_tokens":2}}\n\n' + tail)

    app = web.Application()
    app.router.add_post('/', complete)
    async with TestServer(app) as server:
        native = _native.create_trial('openai-chat')
        try:
            value = await _request(native, dict( url=str(server.make_url('/')), method='POST',
                connection_scope='trial', body_length=0, stream=True, timeout=2))
            assert value.status == ('failed' if error else 'succeeded')
            assert value.error == error
            assert value.usage['completion_tokens'] == 2
            assert len(value.samples) == 1
            assert value.output_chars == 2
            assert value.started_ns <= value.samples[0][0] <= value.completed_ns
        finally:
            await native.close()


@pytest.mark.parametrize('verify', [False, True])
async def test_https_certificate_verification(tmp_path, verify):
    await _assert_https_certificate(tmp_path, verify, version1=False)


@pytest.mark.parametrize('verify', [False, True])
async def test_https_version1_certificate_verification(tmp_path, verify):
    await _assert_https_certificate(tmp_path, verify, version1=True)


async def _assert_https_certificate(tmp_path, verify, version1):
    import ssl
    import subprocess

    key, cert = tmp_path / 'key.pem', tmp_path / 'cert.pem'
    command = ['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
               '-subj', '/CN=localhost', '-keyout', str(key), '-out', str(cert)]
    if version1:
        # No x509_extensions: macOS LibreSSL emits this X.509 v1 certificate.
        config = tmp_path / 'openssl.cnf'
        config.write_text('[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN=localhost\n')
        command.extend(['-config', str(config)])
    subprocess.run(command, check=True, capture_output=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)

    async def complete(request):
        await request.read()
        return web.json_response({'choices': [{'message': {'content': 'ok'}}]})

    app = web.Application()
    app.router.add_post('/', complete)
    server = TestServer(app, scheme='https')
    await server.start_server(ssl=tls)
    native = _native.create_trial('openai-chat')
    try:
        value = await _request(native, dict( url=str(server.make_url('/')), method='POST',
            connection_scope='trial', body_length=0, stream=False, timeout=2, verify_ssl=verify))
        assert value.status == ('failed' if verify else 'succeeded')
        assert value.error_origin == ('transport' if verify else None)
    finally:
        await native.close()
        await server.close()




@pytest.mark.parametrize('fragment', [1, 17, 65536])
async def test_control_counts_business_events_across_fragmented_uploads(fragment):
    await _check_native_control(fragment, {'after_outputs': 2})


async def test_control_timer_begins_at_first_output():
    await _check_native_control(65536, {'after_first_output_ms': 20})


async def _check_native_control(fragment, plan):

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
        native = _native.create_trial('openai-chat')
        try:
            result = await _request(native, dict( url=str(server.make_url('/')),
                method='POST', connection_scope='trial', body_length=0, stream=True,
                timeout=2, plan=plan))
            assert result.status == 'cancelled'
            assert result.error_origin == 'scenario'
            assert len(result.samples) == 2
            assert result.usage['completion_tokens'] == 100
            first = result.samples[0][0]
            assert first - result.started_ns >= 50_000_000
            expected = result.samples[-1][0] if 'after_outputs' in plan else first + 20_000_000
            assert result.trigger_ns == expected
            assert expected <= result.decision_ns <= result.applied_ns
        finally:
            release.set()
            await native.close()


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
            prepared = await runtime.prepare_attempt(_attempt_input(Session(turns=[turn], id="session-fixture-319"), turn, ctx))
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

    async def complete(request):
        await request.read()
        return web.json_response({'choices': [{'message': {'content': 'ok'}}]})

    app = web.Application()
    app.router.add_post('/', complete)
    async with TestServer(app) as server:
        native = _native.create_trial('openai-chat')
        notifications = []
        try:
            handle = native.submit(
                _native.PreparedBody((), 0),
                command(url=str(server.make_url('/')), body_length=0, timeout=2, notify_start=True),
            )
            events = Events(native)
            at = await events.started(handle)
            if at is not None:
                notifications.append(at)
            result = await events.result(handle)
            assert notifications == [result.started_ns]
            assert result.status == 'succeeded'
            assert result.started_ns <= result.completed_ns
            # active_count includes post-result buffer and connection cleanup.
            await handle.settled()
            assert native.active_count == 0
        finally:
            await native.close()
