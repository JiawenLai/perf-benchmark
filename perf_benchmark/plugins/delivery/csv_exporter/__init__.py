"""CSV Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.plugins.delivery.csv_exporter.render import (
    render_comparison_csv,
    render_csv,
)


class CsvExporterFactory(DeliveryPluginFactory):
    pass


class CsvExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


DESCRIPTOR = delivery_descriptor(
    "csv-exporter",
    CsvExporterConfig,
    "exporter",
    CsvExporterFactory(trial_renderer=render_csv, comparison_renderer=render_comparison_csv),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
