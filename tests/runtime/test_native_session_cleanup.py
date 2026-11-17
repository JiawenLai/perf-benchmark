"""A Session boundary must not discard reusable, completed trial requests."""
import asyncio
from time import perf_counter_ns

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark import _native
from tests.runtime.native_support import command


SSE = (b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"length"}],'
       b'"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}\n\n'
       b'data: [DONE]\n\n')


@pytest.mark.parametrize("scope,expected_connections", [("trial", 1), ("session", 4), ("request", 4)])
@pytest.mark.parametrize("status", [200, 503])
async def test_session_close_preserves_completed_trial_reuse(scope, expected_connections, status):
    connections, eof_times = [], {}

    async def complete(request):
        await request.read()
        connections.append(request.transport)
        response = web.StreamResponse(status=status, headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        if status == 200:
            await response.write(SSE)
        # Both DONE and service-error headers can precede the reusable HTTP EOF.
        await asyncio.sleep(.005)
        if status != 200:
            await response.write(b"busy")
        eof_times[request.match_info["session"]] = perf_counter_ns()
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post("/{session}", complete)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat")
        results = []
        try:
            async with asyncio.timeout(3):
                for index in range(4):
                    session = f"s{index}"
                    handle = trial.submit(_native.PreparedBody((), 0), command(
                        url=str(server.make_url(f"/{session}")), session_id=session,
                        connection_scope=scope, stream=True,
                    ))
                    result = await handle.result()
                    results.append(result)
                    assert result.status == ("succeeded" if status == 200 else "failed")
                    assert result.http_status == status
                    await trial.close_session(session)
                    assert handle.settled_done
                    assert trial.active_count == 0
                assert len(set(connections)) == expected_connections
                if scope == "trial":
                    assert all(result.completed_ns < eof_times[f"s{index}"]
                               for index, result in enumerate(results))
        finally:
            await trial.close()
        assert trial.finished


@pytest.mark.parametrize("close", ["session", "trial", "attempt"])
async def test_completed_request_cleanup_remains_bounded_and_cancellable(close):
    release = asyncio.Event()

    async def complete(request):
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(SSE)
        await release.wait()
        return response

    app = web.Application()
    app.router.add_post("/", complete)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat")
        handle = trial.submit(_native.PreparedBody((), 0), command(
            url=str(server.make_url("/")), session_id="s", stream=True,
        ))
        try:
            result = await handle.result()
            assert result.status == "succeeded"
            completed_ns = result.completed_ns
            async with asyncio.timeout(1):
                if close == "session":
                    await trial.close_session("s")
                elif close == "trial":
                    await trial.close()
                else:
                    handle.cancel()
                    await handle.settled()
            assert handle.settled_done
            assert trial.active_count == 0
            assert result.status == "succeeded"
            assert result.completed_ns == completed_ns
        finally:
            release.set()
            await trial.close()
