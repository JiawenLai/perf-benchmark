"""HTML Exporter Delivery Plugin."""

from perf_benchmark.config.models import HtmlExporterPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.results.reports import _render_comparison_html_plugin, _render_html


class HtmlExporterFactory(DeliveryPluginFactory):
    pass


class HtmlExporterConfig(HtmlExporterPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/html-exporter",
    HtmlExporterConfig,
    "exporter",
    HtmlExporterFactory(
        trial_renderer=_render_html, comparison_renderer=_render_comparison_html_plugin
    ),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
