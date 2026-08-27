from __future__ import annotations

from typing import Literal, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_serializer,
    model_validator,
)

from perf_benchmark.core.models import MetricName


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


_REQUEST_METRIC_ALIASES: Mapping[str, str] = {
    "ttft": MetricName.TTFT_MS.value,
    MetricName.TTFT_MS.value: MetricName.TTFT_MS.value,
    "e2e": MetricName.E2E_MS.value,
    MetricName.E2E_MS.value: MetricName.E2E_MS.value,
    "tpot": MetricName.TPOT_MS.value,
    MetricName.TPOT_MS.value: MetricName.TPOT_MS.value,
    MetricName.DECODE_THROUGHPUT.value: MetricName.DECODE_THROUGHPUT.value,
}
_REQUEST_TIME_METRICS = frozenset(
    {
        MetricName.TTFT_MS.value,
        MetricName.E2E_MS.value,
        MetricName.TPOT_MS.value,
    }
)


def _normalize_request_metric(metric: str) -> str:
    token = metric.strip().casefold()
    try:
        return _REQUEST_METRIC_ALIASES[token]
    except KeyError as error:
        raise ValueError(
            f"unknown goodput metric {metric!r}; allowed: "
            f"{', '.join(sorted(_REQUEST_METRIC_ALIASES))}"
        ) from error


class RequestMetricCriterionConfig(_StrictModel):
    """Per-request goodput gate. Use catalog metric names without a statistic suffix.

    Time thresholds are duration strings (``1s``, ``200ms``, ``1m``); throughput is numeric.
    """

    metric: StrictStr
    operator: Literal["<=", ">=", "<", ">"]
    threshold: StrictStr | StrictFloat | StrictInt

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: object) -> object:
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("metric criterion must be an object")
        missing = [key for key in ("metric", "operator", "threshold") if key not in value]
        if missing:
            raise ValueError(f"metric criterion is missing {missing[0]!r}")
        if "statistic" in value:
            raise ValueError(
                "goodput criteria are per-request samples and do not take a statistic; "
                "use metric names like ttft / e2e / tpot / decode_throughput"
            )
        metric = _normalize_request_metric(str(value["metric"]))
        operator = str(value["operator"]).strip()
        threshold = value["threshold"]
        if metric in _REQUEST_TIME_METRICS:
            from perf_benchmark.results.metric_catalog import normalize_threshold

            threshold = normalize_threshold(threshold, "ms")
        else:
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
                raise ValueError("throughput metric threshold must be numeric")
            threshold = float(threshold)
            if threshold < 0:
                raise ValueError("metric threshold must be finite and non-negative")
        return {
            **value,
            "metric": metric,
            "operator": operator,
            "threshold": threshold,
        }

    @field_serializer("threshold")
    def serialize_threshold(self, value: float) -> float | str:
        if self.metric in _REQUEST_TIME_METRICS:
            return f"{value:g}ms"
        return value

    @field_serializer("metric")
    def serialize_metric(self, value: str) -> str:
        for public, sample in (
            ("ttft", MetricName.TTFT_MS.value),
            ("e2e", MetricName.E2E_MS.value),
            ("tpot", MetricName.TPOT_MS.value),
        ):
            if value == sample:
                return public
        return value


class TrialMetricCriterionConfig(_StrictModel):
    """Trial aggregate gate for workload ``slo`` / ``stop``. Prefer ``ttft_p90`` form."""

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

        missing = [key for key in ("metric", "operator", "threshold") if key not in value]
        if missing:
            raise ValueError(f"metric criterion is missing {missing[0]!r}")
        if not isinstance(value["metric"], str) or not isinstance(value["operator"], str):
            raise ValueError("metric criterion metric and operator must be strings")
        statistic = value.get("statistic")
        if statistic is not None and not isinstance(statistic, str):
            raise ValueError("metric criterion statistic must be a string when provided")
        try:
            spec = MetricCriterionSpec.parse(
                metric=value["metric"],
                statistic=statistic,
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
        from perf_benchmark.results.metric_catalog import criterion_unit

        return criterion_unit(self.metric, self.statistic)

    @field_serializer("threshold")
    def serialize_threshold(self, value: float) -> float | str:
        if self.unit in {"ms", "ms/token"}:
            return f"{value:g}ms"
        return value


class OccupancyWindowConfig(_StrictModel):
    """Steady-window thresholds for closed-loop fixed-target occupancy.

    ``name: fixed_target_occupancy`` finds a measured sub-window where occupancy
    stays at least ``min_ratio`` of the load target for ``min_duration_s``.

    The occupancy signal is derived from closed-loop load Activations only:

    - ``fixed-concurrency`` → in-flight requests vs ``concurrency``
    - ``fixed-active-sessions`` → active sessions vs ``active_sessions``

    Open-loop workloads project as ``signal_not_applicable`` (no steady window).
    """

    name: Literal["fixed_target_occupancy"] = "fixed_target_occupancy"
    min_ratio: float = Field(default=0.9, gt=0, le=1)
    min_duration_s: PositiveFloat = 1.0


class ClientHealthConfig(_StrictModel):
    """Optional process CPU/RSS ceilings for Trial qualification.

    ``name: resource_ceilings`` means: when ``max_cpu_utilization`` / ``max_rss_utilization``
    are set, observed process usage must stay at or below them. Omitted thresholds are inactive.

    Tool self-bottleneck signals (event-loop lag, dispatch lag, result queue, FD, connector,
    feed starvation) are Chassis Online Observation / Trial diagnostics, not user quality
    gates: if the benchmark client itself saturates those paths, that is a tool defect to
    surface in telemetry, not a configurable pass/fail threshold.
    """

    name: Literal["resource_ceilings"] = "resource_ceilings"
    max_cpu_utilization: float | None = Field(default=None, gt=0, le=1)
    max_rss_utilization: float | None = Field(default=None, gt=0, le=1)


class ObservationExpositionConfig(_StrictModel):
    """Opt-in Chassis Observation Exposition scrape surface (ADR-0088).

    Omit ``quality.observation_exposition`` entirely to keep exposition disabled.
    When present, Chassis owns ``/metrics`` (Prometheus/OpenMetrics) for Load Engine
    self-observation. This is diagnostic Online Observation, not Result Projection authority.
    Catalog Telemetry Plugins may add sinks but must not own this surface.
    """

    host: str = "127.0.0.1"
    port: int = Field(default=9108, ge=0, le=65535)


class QualityConfig(_StrictModel):
    """Benchmark quality knobs.

    Request/trial gate ownership:

    - ``goodput``: per-request sample gate for goodput counting
    - workload ``slo``: adaptive concurrency search pass/fail
    - workload ``stop``: optional early Sweep termination (omit = off)
    """

    goodput: tuple[RequestMetricCriterionConfig, ...] = ()
    steady: OccupancyWindowConfig = Field(default_factory=OccupancyWindowConfig)
    client_health: ClientHealthConfig = Field(default_factory=ClientHealthConfig)
    observation_exposition: ObservationExpositionConfig | None = None

    @model_validator(mode="after")
    def validate_unique_metrics(self):
        metrics = [item.metric for item in self.goodput]
        if len(metrics) != len(set(metrics)):
            raise ValueError("duplicate goodput criterion metric")
        return self
