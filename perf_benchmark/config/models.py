from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt, SecretStr


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TargetConfig(StrictModel):
    base_url: str
    model: str
    protocol: Literal["openai-chat"] = "openai-chat"
    endpoint: str = "/v1/chat/completions"
    api_key: SecretStr = SecretStr("")
    stream: bool = True
    timeout_s: PositiveFloat = 6 * 60 * 60
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)


class DatasetConfig(StrictModel):
    path: Path
    format: Literal["jsonl", "json-array"] = "jsonl"
    adapter: Literal["openai-messages"] = "openai-messages"
    builder: Literal["independent"] = "independent"
    work_dir: Path
    memory_budget_mb: PositiveInt = 512
    ingest_batch_rows: PositiveInt = 500
    ingest_batch_bytes: PositiveInt = 32 * 1024 * 1024
    prefetch_units: PositiveInt = 256
    prefetch_bytes: PositiveInt = 64 * 1024 * 1024
    cache_policy: Literal["reuse", "run-scoped"] = "reuse"


class SamplingConfigModel(StrictModel):
    selector: Literal[
        "all", "first", "random-without-replacement", "per-group-quota"
    ] = "all"
    orderer: Literal["preserve", "historical-start-time", "random"] = "preserve"
    count: PositiveInt | None = None
    seed: int | None = None
    per_group_count: PositiveInt | None = None
    group_field: Literal["user_key", "group_key"] | None = None


class FixedConcurrencyConfig(StrictModel):
    kind: Literal["fixed-concurrency"] = "fixed-concurrency"
    concurrency: PositiveInt


class RequestRateConfig(StrictModel):
    kind: Literal["request-rate"] = "request-rate"
    request_rate: PositiveFloat
    arrival: Literal["deterministic", "poisson", "gamma"] = "poisson"
    burstiness: PositiveFloat = 1.0
    seed: int = 2024
    max_in_flight_requests: PositiveInt
    duration_s: PositiveFloat | None = None


class HistoricalReplayConfig(StrictModel):
    kind: Literal["historical-replay"] = "historical-replay"
    time_scale: PositiveFloat = 1.0
    max_in_flight_requests: PositiveInt


WorkloadConfig = Annotated[
    FixedConcurrencyConfig | RequestRateConfig | HistoricalReplayConfig,
    Field(discriminator="kind"),
]


class OutputConfig(StrictModel):
    result_db: Path
    console: bool = True
    result_queue_size: PositiveInt = 1000
    result_batch_size: PositiveInt = 200
    result_flush_interval_s: PositiveFloat = 0.2


class EffectiveConfig(StrictModel):
    run_id: str | None = None
    target: TargetConfig
    dataset: DatasetConfig
    sampling: SamplingConfigModel = Field(default_factory=SamplingConfigModel)
    workload: WorkloadConfig
    output: OutputConfig

    def redacted_dict(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["target"]["api_key"] = "**********"
        return data
