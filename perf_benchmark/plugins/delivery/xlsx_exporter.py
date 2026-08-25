"""XLSX Exporter Delivery Plugin."""

from perf_benchmark.config.models import XlsxExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.results.reports import render_comparison_xlsx, render_xlsx


class XlsxExporterFactory(DeliveryPluginFactory):
    pass


class XlsxExporterConfig(XlsxExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/xlsx-exporter",
    XlsxExporterConfig,
    "exporter",
    XlsxExporterFactory(trial_renderer=render_xlsx, comparison_renderer=render_comparison_xlsx),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
