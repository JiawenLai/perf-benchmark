"""Cancellation safety while building the Chat request used by the renderer."""

import asyncio
import json
import threading
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.plugins.executor.openai_chat.cache_prefix import chat_prefix_renderer
from perf_benchmark.runtime.http.request import HttpRequestSpec, PreparedBody


async def test_cancelled_render_joins_body_worker_and_releases_view_before_returning(monkeypatch):
    loop = asyncio.get_running_loop()
    entered, built = asyncio.Event(), asyncio.Event()
    allow_build = threading.Event()
    view = memoryview(b"{}")
    body = PreparedBody((view,), len(view))
    release_calls, posts = [], []
    release = PreparedBody.release

    def record_release(value):
        release_calls.append(value)
        release(value)

    def build_in_worker():
        loop.call_soon_threadsafe(entered.set)
        try:
            if not allow_build.wait(timeout=5):
                raise TimeoutError("body worker was not unblocked")
            return body
        finally:
            loop.call_soon_threadsafe(built.set)

    async def build_body(_spec):
        return await asyncio.to_thread(build_in_worker)

    async def post(request):
        posts.append(await request.read())
        return web.json_response({})

    monkeypatch.setattr(PreparedBody, "release", record_release)
    app = web.Application()
    app.router.add_post("/v1/chat/completions/render", post)
    async with asyncio.timeout(5), TestServer(app) as server:
        spec = HttpRequestSpec(str(server.make_url("/v1/chat/completions")), {}, build_body)
        executor = SimpleNamespace(
            settings_for_trial=lambda _trial: {"verify_ssl": False},
            build_request=lambda _value, _settings: spec,
        )
        value = SimpleNamespace(turn=SimpleNamespace(extra_headers_payload_ref=None))
        async with chat_prefix_renderer(executor, None, 1) as render:
            task = asyncio.create_task(render(value))
            try:
                await entered.wait()
                task.cancel()
                # The cancellation is scheduled before resuming this waiter.
                await asyncio.sleep(0)
                waited_for_body = not task.done()
                allow_build.set()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert waited_for_body, "render cancelled before its body worker finished"
                assert release_calls == [body]
                with pytest.raises(ValueError, match="released memoryview"):
                    len(view)
                assert posts == []
            finally:
                allow_build.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if entered.is_set():
                    await built.wait()
                if not release_calls:
                    view.release()


@pytest.mark.parametrize("part", [
    {"type": "prompt_embeds", "data": "AA=="},
    {"type": "image_url", "image_url": {"url": "https://example.invalid/image.png"}},
], ids=["prompt-embeddings", "image"])
async def test_chat_prefix_rejects_non_text_content_before_contacting_renderer(part):
    parameters = {"model": "mock", "cache_salt": "same-salt"}
    payload = json.dumps({
        **parameters, "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}, part]}],
    }).encode()
    posts = []

    async def post(request):
        posts.append(await request.json())
        return web.json_response({"token_ids": [0, 1], "features": None, **parameters})

    async def build_body(_spec):
        return PreparedBody((payload,), len(payload))

    app = web.Application()
    app.router.add_post("/v1/chat/completions/render", post)
    async with TestServer(app) as server:
        spec = HttpRequestSpec(str(server.make_url("/v1/chat/completions")), parameters, build_body)
        executor = SimpleNamespace(
            settings_for_trial=lambda _trial: {"verify_ssl": False, "model": "mock"},
            build_request=lambda _value, _settings: spec,
        )
        value = SimpleNamespace(turn=SimpleNamespace(extra_headers_payload_ref=None))
        async with chat_prefix_renderer(executor, None, 1) as render:
            with pytest.raises(ValueError):
                await render(value)

    assert posts == []
