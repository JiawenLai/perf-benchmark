"""Built-in independent Plugin declarations registered at process startup."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.config.models import TokenizerConfig
from perf_benchmark.core.models import CachePolicy


class _PluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DatasetPluginConfig(_PluginConfig):
    path: Path | str | None = None
    format: str | None = None
    profile: str | None = None
    profile_settings: dict[str, Any] = {}
    generation: dict[str, Any] | None = None
    tokenizer: TokenizerConfig | None = None
    work_dir: Path | str | None = None
    memory_budget_mb: int = 512
    prefetch_units: int = 256
    prefetch_mb: int | float = 64
    cache_policy: CachePolicy = CachePolicy.REUSE
    media_max_item_bytes: int = 32 * 1024 * 1024
    media_max_aggregate_bytes: int = 256 * 1024 * 1024
    media_max_items: int = 4096
    media_max_items_per_request: int = 32


class WorkloadPluginConfig(_PluginConfig):
    measured_candidates_count: int | str
    concurrency: int | None = None
    concurrencies: tuple[int, ...] | None = None
    request_rate: float | None = None
    time_scale: float | None = None
    active_sessions: int | None = None
    max_active_sessions: int | None = None
    max_in_flight_requests: int | None = None
    max_duration: str | None = None
    warmup: dict[str, Any] | None = None


class ProtocolPluginConfig(_PluginConfig):
    base_url: str
    model: str = ""
    endpoint: str | None = None
    stream: bool = True
    timeout_s: float = 21600
    api_key_strategy: Literal["round-robin", "random"] = "round-robin"
    api_key_weights: tuple[
        Annotated[StrictInt, Field(gt=0)] | Annotated[StrictFloat, Field(gt=0)], ...
    ] | None = None
    extra_headers: dict[str, str] = {}
    extra_body: dict[str, Any] = {}

    @field_validator("api_key_weights")
    @classmethod
    def validate_api_key_weights(
        cls, value: tuple[int | float, ...] | None
    ) -> tuple[int | float, ...] | None:
        if value is not None and any(not math.isfinite(weight) for weight in value):
            raise ValueError("api_key_weights must contain only finite numbers")
        return value

    @model_validator(mode="after")
    def validate_api_key_policy(self):
        if self.api_key_strategy != "random" and self.api_key_weights is not None:
            raise ValueError("api_key_weights may be configured only for random selection")
        return self


class SelectionPluginConfig(_PluginConfig):
    minimum_input_tokens: int | None = None
    maximum_input_tokens: int | None = None
    user_quota: int | None = None


class DeliveryPluginConfig(_PluginConfig):
    output: Path | str | None = None
    connect_timeout_s: float | None = None


def _factory(*_args, **_kwargs):
    raise RuntimeError("Plugin provider factories are assembled by the Benchmark Chassis")


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.contract("dataset", "1")
    catalog.contract("workload", "1")
    catalog.contract("protocol", "1")
    catalog.contract("selection", "1")
    catalog.contract("telemetry", "1")
    catalog.contract("analyzer", "1")
    catalog.contract("exporter", "1")
    catalog.contract("reporter", "1")
    catalog.contract("result-sink", "1")
    for plugin in ("jsonl-dataset", "sharegpt-dataset", "openai-messages-dataset"):
        catalog.register(PluginDescriptor(f"builtin/{plugin}", "1", "run", DatasetPluginConfig, ("dataset",), _factory))
    for plugin in ("fixed-concurrency", "request-rate", "historical-replay", "fixed-active-sessions", "session-request-rate"):
        catalog.register(PluginDescriptor(f"builtin/{plugin}", "1", "run", WorkloadPluginConfig, ("workload",), _factory))
    for plugin in (
        "openai-chat", "openai-responses", "openai-completions", "openai-embeddings",
        "openai-rerank", "openai-audio", "openai-multimodal", "mistral-chat", "kts", "mindie",
    ):
        catalog.register(PluginDescriptor(f"builtin/{plugin}", "1", "run", ProtocolPluginConfig, ("protocol",), _factory))
    catalog.register(PluginDescriptor("builtin/selection", "1", "run", SelectionPluginConfig, ("selection",), _factory))
    for plugin, contract in (
        ("html-exporter", "exporter"),
        ("csv-exporter", "exporter"),
        ("requests-csv-exporter", "exporter"),
        ("xlsx-exporter", "exporter"),
        ("console-reporter", "reporter"),
        ("mysql-result-sink", "result-sink"),
    ):
        catalog.register(PluginDescriptor(f"builtin/{plugin}", "1", "execution", DeliveryPluginConfig, (contract,), _factory))
