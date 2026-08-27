"""Prometheus telemetry Catalog Plugin (extra sink for Chassis TelemetryCollector)."""

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.plugins.observation.common import ObservationPluginFactory, observation_descriptor
from perf_benchmark.plugins.observation.prometheus_telemetry.sink import PrometheusTelemetrySink


class PrometheusTelemetryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_series: int = Field(default=256, gt=0)


DESCRIPTOR = observation_descriptor(
    "prometheus-telemetry",
    PrometheusTelemetryConfig,
    "telemetry",
    ObservationPluginFactory(
        sink=lambda config: PrometheusTelemetrySink(max_series=config.max_series)
    ),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = ["DESCRIPTOR", "PrometheusTelemetrySink", "PrometheusTelemetryConfig", "register"]
