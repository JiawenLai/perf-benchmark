"""HTML Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.delivery.html_exporter.render import (
    render_comparison_html,
    render_html,
)


class HtmlExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


class HtmlExporterPlugin(DeliveryPlugin):
    plugin = "html-exporter"
    config_schema = HtmlExporterConfig
    provides = ("exporter",)
    trial_renderer = staticmethod(render_html)
    comparison_renderer = staticmethod(render_comparison_html)


PLUGIN = HtmlExporterPlugin()
DESCRIPTOR = PLUGIN.descriptor()
HtmlExporterFactory = HtmlExporterPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)
