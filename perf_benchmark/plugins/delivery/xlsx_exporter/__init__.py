"""XLSX Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.plugins.delivery.xlsx_exporter.render import (
    render_comparison_xlsx,
    render_xlsx,
)


class XlsxExporterFactory(DeliveryPluginFactory):
    pass


class XlsxExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


DESCRIPTOR = delivery_descriptor(
    "xlsx-exporter",
    XlsxExporterConfig,
    "exporter",
    XlsxExporterFactory(trial_renderer=render_xlsx, comparison_renderer=render_comparison_xlsx),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
