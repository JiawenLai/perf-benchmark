"""One multibyte character split across two SSE writes stays one output character.

The line buffer must absorb the incomplete UTF-8 before ``from_utf8_lossy``.
A half character must not become U+FFFD and then count as the output character.
"""

import asyncio
import warnings

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark import _native
from tests.runtime.native_support import request as _request


def _split_cjk_frame(cut):
    """Return two invalid-UTF-8 fragments of one SSE line whose text is 你."""
    character = "你".encode()
    assert character == b"\xe4\xbd\xa0"
    frame = b'data: {"choices":[{"delta":{"content":"' + character + b'"}}]}\n\n'
    at = frame.index(character)
    head, rest = frame[: at + cut], frame[at + cut :]
    with pytest.raises(UnicodeDecodeError):
        head.decode()
    with pytest.raises(UnicodeDecodeError):
        rest.decode()
    tail = rest + b'data: {"usage":{"completion_tokens":1}}\n\ndata: [DONE]\n\n'
    return head, tail


@pytest.mark.parametrize("cut", [1, 2])
async def test_cjk_utf8_split_across_sse_writes_counts_one_character(cut):
    head, tail = _split_cjk_frame(cut)

    async def complete(request):
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(head)
        # write() keeps a small body buffered. Flush this fragment before the rest.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            await response.drain()
        await asyncio.sleep(0.02)
        await response.write(tail)
        return response

    app = web.Application()
    app.router.add_post("/", complete)
    async with TestServer(app) as server:
        native = _native.create_trial("openai-chat")
        try:
            value = await _request(native, dict(
                url=str(server.make_url("/")), method="POST", connection_scope="trial",
                body_length=0, stream=True, timeout=2, retain=True,
            ))
        finally:
            await native.close()
    assert value.status == "succeeded", value.error
    assert value.output_chars == 1
    assert len(value.samples) == 1
    assert value.samples[0][1] == 1
    assert b"\xe4\xbd\xa0" in value.continuation
    assert b"\xef\xbf\xbd" not in value.continuation
    assert '"content":"你"' in value.continuation.decode()
