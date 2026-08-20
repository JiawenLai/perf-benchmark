from __future__ import annotations

import pytest
from pydantic import ValidationError

from perf_benchmark.config.models import OpenAIChatProtocolPluginConfig
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.api_keys import build_api_key_selector
from perf_benchmark.protocols.http import (
    HttpRequest,
    apply_request_middlewares,
    build_request_middlewares,
)
from perf_benchmark.protocols.openai_chat import OpenAIChatTarget
from perf_benchmark.protocols.plugins import build_protocol_client
from perf_benchmark.config import TargetConfig


def _spec(request_id: str, attempt_id: str = "attempt") -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id=request_id,
        attempt_id=attempt_id,
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=ChatInput((Message("user", "hello"),)),
        max_output_tokens=8,
    )


def test_random_policy_defaults_to_equal_weights() -> None:
    protocol = OpenAIChatProtocolPluginConfig(api_key_strategy="random")

    selector = build_api_key_selector(("a", "b"), protocol, global_seed=19)

    selections = [selector.select(f"request-{index}") for index in range(1_000)]
    assert 400 < selections.count("a") < 600


@pytest.mark.parametrize(
    "weights",
    (
        (0, 1),
        (-1, 1),
        (float("nan"), 1),
        (float("inf"), 1),
        ("1", 1),
        (True, 1),
    ),
)
def test_api_key_weights_require_positive_finite_numbers(weights: object) -> None:
    with pytest.raises(ValidationError):
        OpenAIChatProtocolPluginConfig(
            api_key_strategy="random",
            api_key_weights=weights,
        )


def test_api_key_weights_reject_invalid_policy_and_key_count() -> None:
    with pytest.raises(ValidationError, match="random"):
        OpenAIChatProtocolPluginConfig(api_key_weights=(1, 2))

    protocol = OpenAIChatProtocolPluginConfig(
        api_key_strategy="random",
        api_key_weights=(1, 2),
    )
    with pytest.raises(ValueError, match="same number"):
        build_api_key_selector(("a",), protocol, global_seed=19)

    empty_weights = OpenAIChatProtocolPluginConfig(
        api_key_strategy="random",
        api_key_weights=(),
    )
    with pytest.raises(ValueError, match="same number"):
        build_api_key_selector(("a",), empty_weights, global_seed=19)

    with pytest.raises(ValueError, match="requires API keys"):
        build_api_key_selector((), protocol, global_seed=19)

    explicit_round_robin = OpenAIChatProtocolPluginConfig(api_key_strategy="round-robin")
    with pytest.raises(ValueError, match="requires API keys"):
        build_api_key_selector((), explicit_round_robin, global_seed=19)

    overflowing = OpenAIChatProtocolPluginConfig(
        api_key_strategy="random",
        api_key_weights=(1e308, 1e308),
    )
    with pytest.raises(ValueError, match="total must be finite"):
        build_api_key_selector(("a", "b"), overflowing, global_seed=19)


def test_weighted_random_selection_is_reproducible_and_order_independent() -> None:
    protocol = OpenAIChatProtocolPluginConfig(
        api_key_strategy="random",
        api_key_weights=(1, 3),
    )
    request_ids = tuple(f"request-{index}" for index in range(1_000))
    forward = build_api_key_selector(("a", "b"), protocol, global_seed=101)
    reverse = build_api_key_selector(("a", "b"), protocol, global_seed=101)

    first = {request_id: forward.select(request_id) for request_id in request_ids}
    second = {request_id: reverse.select(request_id) for request_id in reversed(request_ids)}

    assert first == second
    assert 700 < tuple(first.values()).count("b") < 800
    changed_seed = build_api_key_selector(("a", "b"), protocol, global_seed=102)
    assert any(changed_seed.select(request_id) != first[request_id] for request_id in request_ids)


def test_random_request_middleware_preserves_retry_affinity() -> None:
    protocol = OpenAIChatProtocolPluginConfig(
        api_key_strategy="random",
        api_key_weights=(1, 4),
    )
    selector = build_api_key_selector(("a", "b"), protocol, global_seed=101)
    target = OpenAIChatTarget(base_url="http://localhost", model="m")
    middlewares = build_request_middlewares(target, 1, api_key_selector=selector)
    request = HttpRequest("http://localhost", {}, json_body={})

    first = apply_request_middlewares(request, _spec("logical", "attempt-1"), middlewares)
    retry = apply_request_middlewares(request, _spec("logical", "attempt-2"), middlewares)

    assert first.headers["Authorization"] == retry.headers["Authorization"]


@pytest.mark.asyncio
async def test_protocol_client_default_middlewares_keep_the_selector() -> None:
    protocol = OpenAIChatProtocolPluginConfig(api_key_strategy="random")
    selector = build_api_key_selector(("a", "b"), protocol, global_seed=19)
    client = build_protocol_client(
        TargetConfig(base_url="http://localhost"),
        timeout_s=1,
        max_connections=1,
        api_key_selector=selector,
    )
    try:
        assert client.middlewares[0].api_key_selector is selector
    finally:
        await client.close()
