"""CSV Exporter Delivery Plugin."""

from perf_benchmark.config.models import CsvExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.results.reports import _render_comparison_csv_plugin, _render_csv


class CsvExporterFactory(DeliveryPluginFactory):
    pass


class CsvExporterConfig(CsvExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/csv-exporter",
    CsvExporterConfig,
    "exporter",
    CsvExporterFactory(
        trial_renderer=_render_csv, comparison_renderer=_render_comparison_csv_plugin
    ),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
