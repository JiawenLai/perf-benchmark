"""Prometheus projection of GenAI inference and embeddings token usage."""

from collections.abc import Mapping

from prometheus_client import CollectorRegistry, Counter, Histogram


_LABELS = (
    "gen_ai_operation_name",
    "gen_ai_provider_name",
    "gen_ai_request_model",
)
_EMBEDDINGS_TOKEN_BUCKETS = (
    1, 4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144,
    1048576, 4194304, 16777216, 67108864,
)
_USAGE_METRICS = (
    ("prompt_tokens", "input_tokens", "Provider-reported input tokens, including cache reads."),
    ("completion_tokens", "output_tokens", "Provider-reported output tokens."),
    ("cached_tokens", "cache_read_input_tokens", "Provider-reported input tokens read from cache."),
)


class GenAIUsageCounters:
    def __init__(self, registry: CollectorRegistry) -> None:
        self._counters = {
            field: Counter(f"gen_ai_client_inference_usage_{metric}", help_text,
                           (*_LABELS, "gen_ai_token_modality"), registry=registry)
            for field, metric, help_text in _USAGE_METRICS
        }
        self._embeddings_input_tokens = Histogram(
            "gen_ai_client_embeddings_operation_input_tokens",
            "Provider-reported input tokens per embeddings operation, or zero when unavailable.",
            (*_LABELS, "error_type"),
            registry=registry,
            buckets=_EMBEDDINGS_TOKEN_BUCKETS,
        )

    def observe(
        self,
        operation: str,
        provider: str,
        model: str | None,
        usage: Mapping[str, int],
        *,
        error_type: str = "",
    ) -> None:
        if operation == "embeddings":
            count = usage.get("prompt_tokens", 0)
            if type(count) is int and count >= 0:
                self._embeddings_input_tokens.labels(operation, provider, model or "", error_type).observe(count)
            return

        for field, counter in self._counters.items():
            count = usage.get(field)
            if type(count) is int and count > 0:
                counter.labels(operation, provider, model or "", "unknown").inc(count)
