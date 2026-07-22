from __future__ import annotations

import pytest

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import (
    TimeoutMiddleware,
    apply_request_middlewares,
    build_request_middlewares,
    request_middleware_manifest,
)
from perf_benchmark.protocols.openai_chat import (
    OpenAIChatEncoder,
    OpenAIChatTarget,
)
from perf_benchmark.protocols.transport import AioHttpTransport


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

    manifest = request_middleware_manifest(target, 7)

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
        async with AioHttpTransport().send(request):
            pass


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
