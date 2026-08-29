"""XLSX Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.delivery.xlsx_exporter.render import (
    render_comparison_xlsx,
    render_xlsx,
)


class XlsxExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


class XlsxExporterPlugin(DeliveryPlugin):
    plugin = "xlsx-exporter"
    config_schema = XlsxExporterConfig
    provides = ("exporter",)
    trial_renderer = staticmethod(render_xlsx)
    comparison_renderer = staticmethod(render_comparison_xlsx)


PLUGIN = XlsxExporterPlugin()
DESCRIPTOR = PLUGIN.descriptor()
XlsxExporterFactory = XlsxExporterPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
