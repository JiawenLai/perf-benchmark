from typing import cast

from prometheus_client import CollectorRegistry

from perf_benchmark.integrations.gen_ai_usage import GenAIUsageCounters


def test_counts_reported_token_usage_by_operation_and_model():
    registry = CollectorRegistry()
    counters = GenAIUsageCounters(registry)
    counters.observe("chat", "openai", "example-model", {
        "prompt_tokens": 12, "completion_tokens": 4, "cached_tokens": 3,
    })
    counters.observe("chat", "openai", "example-model", {
        "prompt_tokens": 17, "completion_tokens": 6, "cached_tokens": 8,
    })
    counters.observe("text_completion", "openai", None, {"prompt_tokens": 2})

    labels = {
        "gen_ai_operation_name": "chat",
        "gen_ai_provider_name": "openai",
        "gen_ai_request_model": "example-model",
        "gen_ai_token_modality": "unknown",
    }
    input_metric = "gen_ai_client_inference_usage_input_tokens_total"
    assert registry.get_sample_value(input_metric, labels) == 29
    assert registry.get_sample_value(
        "gen_ai_client_inference_usage_output_tokens_total", labels,
    ) == 10
    assert registry.get_sample_value(
        "gen_ai_client_inference_usage_cache_read_input_tokens_total", labels,
    ) == 11
    assert registry.get_sample_value(input_metric, labels | {
        "gen_ai_operation_name": "text_completion", "gen_ai_request_model": "",
    }) == 2


def test_omits_unreported_or_non_positive_usage_series():
    registry = CollectorRegistry()
    counters = GenAIUsageCounters(registry)
    counters.observe("chat", "openai", None, {})
    counters.observe("chat", "openai", None, {
        "prompt_tokens": True, "completion_tokens": -1, "cached_tokens": 0,
    })
    counters.observe("chat", "openai", None, {
        "prompt_tokens": cast(int, "12"), "completion_tokens": cast(int, 4.0),
        "total_tokens": 16,
    })

    assert not any(family.samples for family in registry.collect())


def test_observes_embeddings_input_tokens_in_the_embeddings_histogram():
    registry = CollectorRegistry()
    counters = GenAIUsageCounters(registry)
    counters.observe("embeddings", "openai", "example-model", {
        "prompt_tokens": 16, "total_tokens": 123, "completion_tokens": 7,
    })
    counters.observe("embeddings", "openai", "example-model", {"prompt_tokens": 17})

    metric = "gen_ai_client_embeddings_operation_input_tokens"
    labels = {
        "gen_ai_operation_name": "embeddings",
        "gen_ai_provider_name": "openai",
        "gen_ai_request_model": "example-model",
        "error_type": "",
    }
    family = next((family for family in registry.collect() if family.name == metric), None)
    assert family is not None
    assert family.type == "histogram"
    assert [
        (float(sample.labels["le"]), sample.value)
        for sample in family.samples if sample.name == f"{metric}_bucket"
    ] == [
        (1, 0), (4, 0), (16, 1), (64, 2), (256, 2), (1024, 2), (4096, 2),
        (16384, 2), (65536, 2), (262144, 2), (1048576, 2), (4194304, 2),
        (16777216, 2), (67108864, 2), (float("inf"), 2),
    ]
    assert registry.get_sample_value(f"{metric}_count", labels) == 2
    assert registry.get_sample_value(f"{metric}_sum", labels) == 33
    assert not any(
        family.samples for family in registry.collect()
        if family.name.startswith("gen_ai_client_inference_usage_")
    )


def test_observes_zero_for_embeddings_without_reported_input_tokens():
    registry = CollectorRegistry()
    counters = GenAIUsageCounters(registry)
    counters.observe("embeddings", "openai", None, {"total_tokens": 50})
    counters.observe("embeddings", "openai", None, {"prompt_tokens": 0})
    counters.observe("embeddings", "openai", None, {}, error_type="429")

    metric = "gen_ai_client_embeddings_operation_input_tokens"
    labels = {
        "gen_ai_operation_name": "embeddings",
        "gen_ai_provider_name": "openai",
        "gen_ai_request_model": "",
        "error_type": "",
    }
    assert registry.get_sample_value(f"{metric}_count", labels) == 2
    assert registry.get_sample_value(f"{metric}_sum", labels) == 0
    assert registry.get_sample_value(f"{metric}_bucket", labels | {"le": "1.0"}) == 2
    assert registry.get_sample_value(f"{metric}_count", labels | {"error_type": "429"}) == 1
    assert registry.get_sample_value(f"{metric}_sum", labels | {"error_type": "429"}) == 0


def test_skips_invalid_embeddings_input_token_counts():
    registry = CollectorRegistry()
    counters = GenAIUsageCounters(registry)
    for invalid_count in (-1, True, cast(int, 4.0), cast(int, "12")):
        counters.observe("embeddings", "openai", None, {"prompt_tokens": invalid_count})
    counters.observe("embeddings", "openai", None, {"prompt_tokens": 8})

    labels = {
        "gen_ai_operation_name": "embeddings",
        "gen_ai_provider_name": "openai",
        "gen_ai_request_model": "",
        "error_type": "",
    }
    assert registry.get_sample_value(
        "gen_ai_client_embeddings_operation_input_tokens_count", labels,
    ) == 1
