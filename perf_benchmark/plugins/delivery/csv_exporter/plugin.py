"""CSV Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.delivery.csv_exporter.render import (
    render_comparison_csv,
    render_csv,
)


class CsvExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


class CsvExporterPlugin(DeliveryPlugin):
    plugin = "csv-exporter"
    config_schema = CsvExporterConfig
    provides = ("exporter",)
    trial_renderer = staticmethod(render_csv)
    comparison_renderer = staticmethod(render_comparison_csv)


PLUGIN = CsvExporterPlugin()
DESCRIPTOR = PLUGIN.descriptor()
CsvExporterFactory = CsvExporterPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
