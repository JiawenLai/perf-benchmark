"""XLSX Exporter Delivery Plugin."""

from perf_benchmark.config.models import XlsxExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.results.reports import _render_comparison_xlsx_plugin, _render_xlsx


class XlsxExporterFactory(DeliveryPluginFactory):
    pass


class XlsxExporterConfig(XlsxExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/xlsx-exporter",
    XlsxExporterConfig,
    "exporter",
    XlsxExporterFactory(
        trial_renderer=_render_xlsx, comparison_renderer=_render_comparison_xlsx_plugin
    ),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
