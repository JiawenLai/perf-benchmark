from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import (
    HttpRequest,
    TimeoutMiddleware,
    apply_request_middlewares,
    build_request_middlewares,
)
from perf_benchmark.protocols.api_keys import RoundRobinApiKeySelector, load_api_keys
from perf_benchmark.protocols.openai_chat import (
    OpenAIChatEncoder,
    OpenAIChatTarget,
)
from perf_benchmark.transport import AioHttpTransport


@asynccontextmanager
async def _delayed_server():
    async def handler(_request):
        await asyncio.sleep(0.02)
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_post("/", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        await runner.cleanup()


def _spec() -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request-id",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=ChatInput((Message("user", "hello"),)),
        max_output_tokens=8,
    )


def test_frozen_middleware_chain_applies_headers_then_timeout() -> None:
    target = OpenAIChatTarget(
        base_url="http://localhost",
        model="m",
        api_key="secret",
        extra_headers={"X-Trace": "trace"},
        request_id_header="x-request-id",
    )
    encoded = OpenAIChatEncoder().encode(_spec(), target)
    middlewares = build_request_middlewares(target, 12.5)

    request = apply_request_middlewares(encoded, _spec(), middlewares)

    assert isinstance(middlewares, tuple)
    assert [item.name for item in middlewares] == ["request-headers", "timeout"]
    assert encoded.headers == {} and encoded.timeout_s is None
    assert request.headers == {
        "Authorization": "Bearer secret",
        "Content-Type": "application/json",
        "X-Trace": "trace",
        "x-request-id": "request-id",
    }
    assert request.timeout_s == 12.5


def test_middleware_manifest_is_ordered_and_redacts_header_values() -> None:
    target = OpenAIChatTarget(
        base_url="http://localhost",
        model="m",
        api_key="secret",
        extra_headers={"X-Secret": "do-not-persist"},
    )

    manifest = [item.manifest() for item in build_request_middlewares(target, 7)]

    assert [item["name"] for item in manifest] == ["request-headers", "timeout"]
    assert manifest[0]["config"]["header_names"] == ["X-Secret"]
    assert "do-not-persist" not in str(manifest)
    assert "api_key" not in str(manifest)


def test_timeout_middleware_rejects_non_positive_values() -> None:
    with pytest.raises(ValueError, match="positive"):
        TimeoutMiddleware(0)


@pytest.mark.asyncio
async def test_transport_rejects_requests_that_bypass_timeout_middleware() -> None:
    request = OpenAIChatEncoder().encode(
        _spec(), OpenAIChatTarget(base_url="http://localhost", model="m")
    )

    with pytest.raises(ValueError, match="timeout middleware"):
        async with AioHttpTransport().send(request, attempt_id="middleware-attempt"):
            pass


@pytest.mark.asyncio
async def test_transport_diagnostics_measure_real_connector_contention() -> None:
    transport = AioHttpTransport(max_connections=1)

    async def send(url, attempt_id):
        request = HttpRequest(url, {}, json_body={}, timeout_s=1)
        async with transport.send(request, attempt_id=attempt_id) as response:
            await response.read()

    try:
        async with _delayed_server() as url:
            await asyncio.gather(send(url, "middleware-attempt-a"), send(url, "middleware-attempt-b"))
        diagnostics = transport.diagnostics()
    finally:
        await transport.close()

    assert diagnostics["max_acquired"] == 1
    assert diagnostics["max_waiters"] >= 1
    assert diagnostics["owned_sockets_high_water"] == 1
    assert diagnostics["connector_utilization"] == 1
    assert diagnostics["connection_acquisition_wait_ms"] > 0
    assert diagnostics["connection_acquisition_wait_total_ms"] >= diagnostics[
        "connection_acquisition_wait_ms"
    ]
    assert diagnostics["connection_acquisition_wait_count"] == 1
    assert diagnostics["connections_created"] == 1
    assert diagnostics["connections_reused"] >= 1
    assert diagnostics["connection_errors"] == 0


def test_header_middleware_rejects_request_id_override() -> None:
    target = OpenAIChatTarget(
        base_url="http://localhost",
        model="m",
        request_id_header="X-Request-ID",
        extra_headers={"x-request-id": "spoofed"},
    )

    with pytest.raises(ValueError, match="request ID"):
        apply_request_middlewares(
            OpenAIChatEncoder().encode(_spec(), target),
            _spec(),
            build_request_middlewares(target, 1),
        )


def test_api_key_environment_supports_trimmed_comma_separated_values() -> None:
    assert load_api_keys({"PERF_TARGET_API_KEYS": " key-a, key-b "}) == ("key-a", "key-b")


def test_round_robin_selector_keeps_retry_affinity() -> None:
    selector = RoundRobinApiKeySelector(("a", "b"))
    assert [selector.select(str(i)) for i in range(4)] == ["a", "b", "a", "b"]
    assert selector.select("1") == "b"
