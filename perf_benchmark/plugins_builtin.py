"""Built-in independent Plugin declarations registered at process startup."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.config.models import (
    ConsoleReporterPluginConfig,
    CsvExporterPluginConfig,
    HtmlExporterPluginConfig,
    MySqlResultSinkPluginConfig,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TokenizerConfig,
    RequestsCsvExporterPluginConfig,
    XlsxExporterPluginConfig,
)
from perf_benchmark.core.models import CachePolicy
from perf_benchmark.core.models import ExhaustionPolicy, ReadyDispatch, SessionErrorAction
from perf_benchmark.scheduling.models import ContextConfig, SessionAdmissionConfig, ThinkTimeConfig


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
    arrival: str | None = None
    burstiness: float | None = None
    time_scale: float | None = None
    active_sessions: int | None = None
    max_active_sessions: int | None = None
    max_in_flight_requests: int | None = None
    max_duration: str | None = None
    duration_s: float | None = None
    think_time: ThinkTimeConfig | None = None
    context: ContextConfig | None = None
    skip_first_turn: bool | None = None
    max_request_turns: int | None = None
    error_policy: SessionErrorAction | None = None
    on_exhaustion: ExhaustionPolicy | None = None
    ready_selection: ReadyDispatch | None = None
    session_reselection_probability: float | None = None
    session_admission: SessionAdmissionConfig | None = None
    warmup: dict[str, Any] | None = None
    cancel: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None


class ProtocolPluginConfig(_PluginConfig):
    base_url: str
    model: str = ""
    endpoint: str | None = None
    stream: bool = True
    timeout_s: float = 21600
    api_key_strategy: str = "round-robin"
    api_key_weights: tuple[int | float, ...] | None = None
    extra_headers: dict[str, str] = {}
    extra_body: dict[str, Any] = {}


class SelectionPluginConfig(_PluginConfig):
    minimum_input_tokens: int | None = None
    maximum_input_tokens: int | None = None
    user_quota: int | None = None


def _factory(config=None, **_kwargs):
    """Return the validated activation config for the Chassis-owned assembly seam."""
    return config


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
    for plugin, contract, schema in (
        ("html-exporter", "exporter", HtmlExporterPluginConfig),
        ("csv-exporter", "exporter", CsvExporterPluginConfig),
        ("requests-csv-exporter", "exporter", RequestsCsvExporterPluginConfig),
        ("xlsx-exporter", "exporter", XlsxExporterPluginConfig),
        ("console-reporter", "reporter", ConsoleReporterPluginConfig),
        ("mysql-result-sink", "result-sink", MySqlResultSinkPluginConfig),
    ):
        catalog.register(
            PluginDescriptor(f"builtin/{plugin}", "1", "execution", schema, (contract,), _factory)
        )
