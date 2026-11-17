"""Validate an explicit warmup dataset without starting a second Run."""

import pytest

from perf_benchmark.app.cache_warmup import CacheWarmupSettings
from perf_benchmark.app.preparation import ServicePreparation


def policy():
    return {"source": "dataset", "sessions": 4, "max_tokens": 1, "dataset": {
        "loader": {"plugin": "hf-datasets", "settings": {
            "dataset": "json", "data_files": ["prefix.jsonl"], "split": "train",
        }},
        "normalization": {"plugin": "openai-messages"},
        "selector": {"plugin": "all"},
    }}


@pytest.mark.parametrize("invalid", [None, {}, [], {"loader": {}},
    {**policy()["dataset"], "executor": {}},
    {**policy()["dataset"], "loader": {"plugin": "hf-datasets", "settings": []}},
    {**policy()["dataset"], "selector": {"plugin": "all", "unknown": 1}},
])
def test_dataset_bindings_are_validated(invalid):
    value = policy()
    value["dataset"] = invalid
    with pytest.raises((ValueError, TypeError)):
        CacheWarmupSettings.parse(value)


@pytest.mark.parametrize("tokens", [None, 0, -1, True, 1.5, "1"])
def test_dataset_output_limit_must_be_a_positive_integer(tokens):
    with pytest.raises((ValueError, TypeError)):
        CacheWarmupSettings.parse({**policy(), "max_tokens": tokens})


def test_dataset_policy_is_frozen_and_preserves_budget_when_limit_is_omitted():
    value = policy()
    del value["max_tokens"]
    parsed = CacheWarmupSettings.parse(value)
    value["dataset"]["loader"]["settings"]["data_files"][0] = "changed.jsonl"
    assert parsed.dataset["loader"]["settings"]["data_files"] == ("prefix.jsonl",)
    fact = parsed.initial_fact()
    assert fact.output_policy == "preserve" and fact.max_output_tokens is None
    assert CacheWarmupSettings.parse(policy()).initial_fact().max_output_tokens == 1


def test_plain_zero_service_warmup_still_fails_but_dataset_mode_can_disable_it():
    executor = {"plugin": "openai-chat", "settings": {"cache_isolation": "salt"}}
    preparation = {"adapter": "vllm", "exclusive": True, "warmup_requests": 0}
    with pytest.raises(ValueError, match="warmup_requests"):
        ServicePreparation(preparation, executor)
    assert ServicePreparation({**preparation, "cache_warmup": policy()}, executor).settings["warmup_requests"] == 0
    for value in (False, -1, "0"):
        with pytest.raises((ValueError, TypeError)):
            ServicePreparation({**preparation, "warmup_requests": value, "cache_warmup": policy()}, executor)


def test_dataset_mode_does_not_accept_token_prefix_options():
    with pytest.raises(ValueError):
        CacheWarmupSettings.parse({**policy(), "tokens": 12})
    with pytest.raises(ValueError):
        CacheWarmupSettings.parse({"source": "first_turns", "sessions": 2, "max_tokens": 1})
