from __future__ import annotations

from typing import Literal, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    PositiveFloat,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_serializer,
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
    metric: StrictStr
    statistic: StrictStr
    operator: StrictStr
    threshold: StrictStr | StrictFloat | StrictInt

    @model_validator(mode="before")
    @classmethod
    def validate_catalog(cls, value: object) -> object:
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("metric criterion must be an object")
        from perf_benchmark.results.metric_catalog import MetricCriterionSpec

        missing = [
            key for key in ("metric", "statistic", "operator", "threshold") if key not in value
        ]
        if missing:
            raise ValueError(f"metric criterion is missing {missing[0]!r}")
        if any(not isinstance(value[key], str) for key in ("metric", "statistic", "operator")):
            raise ValueError("metric criterion metric, statistic, and operator must be strings")
        try:
            spec = MetricCriterionSpec.parse(
                metric=value["metric"],
                statistic=value["statistic"],
                operator=value["operator"],
                threshold=value["threshold"],
            )
        except (TypeError, AttributeError, ValueError) as error:
            raise ValueError(str(error)) from error
        return {
            **value,
            "metric": spec.metric,
            "statistic": spec.statistic,
            "operator": spec.operator,
            "threshold": spec.threshold,
        }

    @property
    def unit(self) -> str:
        from perf_benchmark.results.metric_catalog import METRIC_UNITS

        return METRIC_UNITS[self.metric]

    @field_serializer("threshold")
    def serialize_threshold(self, value: float) -> float | str:
        if self.unit == "ms":
            return f"{value:g}ms"
        return value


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
