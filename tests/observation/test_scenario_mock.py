"""The local scenario service exposes the streams it is actually serving."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer
from prometheus_client.parser import text_string_to_metric_families

from examples.scenarios.mock_server import application


async def test_metrics_count_only_active_chat_streams():
    app = application()
    started = asyncio.Event()
    release = asyncio.Event()

    async def hold_stream(request, response):
        if request.path == "/v1/chat/completions":
            started.set()
            await release.wait()

    app.on_response_prepare.append(hold_stream)
    async with TestClient(TestServer(app)) as client:
        async def running():
            async with client.get("/metrics") as response:
                assert response.status == 200
                metrics = text_string_to_metric_families(await response.text())
                return next(sample.value for metric in metrics for sample in metric.samples
                            if sample.name == "vllm:num_requests_running")

        assert await running() == 0
        body = {"model": "mock-model", "messages": [{"role": "user", "content": "hello"}]}
        pending = asyncio.create_task(client.post("/v1/chat/completions", json=body))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            assert await running() == 1
        finally:
            release.set()
            async with await pending as response:
                assert b"[DONE]" in await response.read()
        assert await running() == 0
