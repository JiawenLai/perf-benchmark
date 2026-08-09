from __future__ import annotations

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    PositiveFloat,
    model_validator,
)

from perf_benchmark.core.models import CriteriaLogic, MetricName


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RequestMetricCriterionConfig(_StrictModel):
    metric: Literal[
        MetricName.TTFT_MS,
        MetricName.E2E_MS,
        MetricName.TPOT_MS,
        MetricName.DECODE_THROUGHPUT,
    ]
    operator: Literal["<=", ">=", "<", ">"]
    threshold: NonNegativeFloat


class TrialMetricCriterionConfig(_StrictModel):
    metric: Literal[
        "request_throughput",
        "output_token_throughput",
        "ttft_mean",
        "ttft_p50",
        "ttft_p90",
        "ttft_p95",
        "ttft_p99",
        "e2e_mean",
        "e2e_p50",
        "e2e_p90",
        "e2e_p95",
        "e2e_p99",
        "tpot_mean",
        "tpot_p50",
        "tpot_p90",
        "tpot_p95",
        "tpot_p99",
        "decode_throughput_mean",
        "decode_throughput_p50",
        "decode_throughput_p90",
        "decode_throughput_p95",
        "decode_throughput_p99",
    ]
    operator: Literal["<=", ">=", "<", ">"]
    threshold: NonNegativeFloat


class OccupancyWindowConfig(_StrictModel):
    kind: Literal["occupancy_v1"] = "occupancy_v1"
    min_occupancy_ratio: float = Field(default=0.9, gt=0, le=1)
    min_duration_s: PositiveFloat = 1.0
    fallback: Literal["unavailable"] = "unavailable"


class ClientHealthConfig(_StrictModel):
    kind: Literal["client_health_v1"] = "client_health_v1"
    max_event_loop_lag_ms: NonNegativeFloat | None = None
    max_dispatch_lag_ms: NonNegativeFloat | None = None
    max_cpu_utilization: float | None = Field(default=None, gt=0, le=1)
    max_rss_utilization: float | None = Field(default=None, gt=0, le=1)
    max_result_queue_utilization: float | None = Field(default=None, gt=0, le=1)
    max_fd_utilization: float | None = Field(default=None, gt=0, le=1)
    max_connector_utilization: float | None = Field(default=None, gt=0, le=1)
    max_connection_acquisition_wait_ms: NonNegativeFloat | None = None
    max_feed_starvation_ms: NonNegativeFloat | None = None


class QualityConfig(_StrictModel):
    goodput: tuple[RequestMetricCriterionConfig, ...] = ()
    sweep_guard: tuple[TrialMetricCriterionConfig, ...] = ()
    capacity: tuple[TrialMetricCriterionConfig, ...] = ()
    sweep_guard_logic: CriteriaLogic = CriteriaLogic.ALL
    capacity_logic: CriteriaLogic = CriteriaLogic.ALL
    steady: OccupancyWindowConfig = Field(default_factory=OccupancyWindowConfig)
    client_health: ClientHealthConfig = Field(default_factory=ClientHealthConfig)

    @model_validator(mode="after")
    def validate_unique_metrics(self):
        for name, criteria in (
            ("goodput", self.goodput),
            ("sweep_guard", self.sweep_guard),
            ("capacity", self.capacity),
        ):
            metrics = [item.metric for item in criteria]
            if len(metrics) != len(set(metrics)):
                raise ValueError(f"duplicate {name} criterion metric")
        return self
