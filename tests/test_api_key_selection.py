from __future__ import annotations

import pytest
from pydantic import ValidationError

from perf_benchmark.config.models import OpenAIChatProtocolPluginConfig
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.api_keys import build_api_key_selector, load_api_keys
from perf_benchmark.protocols.http import HttpRequest, apply_request_middlewares, build_request_middlewares
from perf_benchmark.plugins.protocol.openai_chat.runtime import OpenAIChatTarget


def _spec(request_id: str, ordinal: int, attempt_id: str = "attempt") -> RequestSpec:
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
        logical_request_ordinal=ordinal,
    )


def test_api_key_environment_contract() -> None:
    assert load_api_keys({}) == ()
    assert load_api_keys({"PERF_TARGET_API_KEY": " one "}) == ("one",)
    assert load_api_keys({"PERF_TARGET_API_KEYS": " one, two "}) == ("one", "two")
    with pytest.raises(ValueError, match="mutually exclusive"):
        load_api_keys({"PERF_TARGET_API_KEY": "one", "PERF_TARGET_API_KEYS": "two"})
    with pytest.raises(ValueError, match="empty"):
        load_api_keys({"PERF_TARGET_API_KEYS": "one,,two"})
    with pytest.raises(ValueError, match="duplicate"):
        load_api_keys({"PERF_TARGET_API_KEYS": "one,one"})
    with pytest.raises(ValueError, match="control"):
        load_api_keys({"PERF_TARGET_API_KEY": "one\nBearer two"})


def test_no_keys_keep_the_protocol_unauthenticated() -> None:
    assert build_api_key_selector((), OpenAIChatProtocolPluginConfig(), global_seed=19) is None


def test_no_keys_reject_non_default_selection() -> None:
    protocol = OpenAIChatProtocolPluginConfig(api_key_strategy="random")
    with pytest.raises(ValueError, match="requires API keys"):
        build_api_key_selector((), protocol, global_seed=19)


def test_round_robin_uses_stable_logical_request_ordinal_not_call_order() -> None:
    protocol = OpenAIChatProtocolPluginConfig()
    forward = build_api_key_selector(("a", "b", "c"), protocol, global_seed=19)
    reverse = build_api_key_selector(("a", "b", "c"), protocol, global_seed=19)
    assert forward is not None and reverse is not None

    expected = {
        request_id: forward.select(request_id, ordinal)
        for ordinal, request_id in enumerate(("r0", "r1", "r2", "r3"))
    }
    observed = {
        request_id: reverse.select(request_id, ordinal)
        for ordinal, request_id in reversed(tuple(enumerate(("r0", "r1", "r2", "r3"))))
    }

    assert observed == expected == {"r0": "a", "r1": "b", "r2": "c", "r3": "a"}


def test_weighted_random_is_reproducible_and_retry_affine() -> None:
    protocol = OpenAIChatProtocolPluginConfig(
        api_key_strategy="random", api_key_weights=(1, 4)
    )
    selector = build_api_key_selector(("a", "b"), protocol, global_seed=101)
    assert selector is not None
    first = selector.select("logical", 7)
    retry = selector.select("logical", 7)
    assert first == retry
    assert selector.slot("logical", 7) == (0 if first == "a" else 1)


@pytest.mark.parametrize("weights", ((0, 1), (-1, 1), (float("nan"), 1), (float("inf"), 1), ("1", 1), (True, 1)))
def test_api_key_weights_require_positive_finite_numbers(weights: object) -> None:
    with pytest.raises(ValidationError):
        OpenAIChatProtocolPluginConfig(api_key_strategy="random", api_key_weights=weights)


def test_request_middleware_preserves_static_auth_or_applies_selected_key() -> None:
    target = OpenAIChatTarget(
        base_url="http://localhost", model="m", extra_headers={"Authorization": "custom"}
    )
    request = HttpRequest("http://localhost", {}, json_body={})
    unmanaged = apply_request_middlewares(
        request, _spec("r0", 0), build_request_middlewares(target, 1)
    )
    selector = build_api_key_selector(
        ("a", "b"), OpenAIChatProtocolPluginConfig(), global_seed=19
    )
    managed = apply_request_middlewares(
        request,
        _spec("r1", 1),
        build_request_middlewares(target, 1, api_key_selector=selector),
    )

    assert unmanaged.headers["Authorization"] == "custom"
    assert unmanaged.api_key_slot is None
    assert managed.headers["Authorization"] == "Bearer b"
    assert managed.api_key_slot == 1
