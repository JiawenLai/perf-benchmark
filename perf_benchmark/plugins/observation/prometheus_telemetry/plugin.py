"""Prometheus telemetry Catalog Plugin (extra sink for Chassis TelemetryCollector)."""

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.plugins.observation.contract import ObservationPlugin
from perf_benchmark.plugins.observation.prometheus_telemetry.sink import PrometheusTelemetrySink


class PrometheusTelemetryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_series: int = Field(default=256, gt=0)


class PrometheusTelemetryPlugin(ObservationPlugin):
    plugin = "prometheus-telemetry"
    config_schema = PrometheusTelemetryConfig
    provides = ("telemetry",)

    def sink(self, config: PrometheusTelemetryConfig) -> PrometheusTelemetrySink:
        return PrometheusTelemetrySink(max_series=config.max_series)


PLUGIN = PrometheusTelemetryPlugin()
DESCRIPTOR = PLUGIN.descriptor()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "DESCRIPTOR",
    "PLUGIN",
    "PrometheusTelemetryConfig",
    "PrometheusTelemetryPlugin",
    "PrometheusTelemetrySink",
    "register",
]
