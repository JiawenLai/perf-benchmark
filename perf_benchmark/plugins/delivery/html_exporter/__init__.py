"""HTML Exporter Delivery Plugin."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.plugins.delivery.html_exporter.render import (
    render_comparison_html,
    render_html,
)


class HtmlExporterFactory(DeliveryPluginFactory):
    pass


class HtmlExporterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: Path


DESCRIPTOR = delivery_descriptor(
    "html-exporter",
    HtmlExporterConfig,
    "exporter",
    HtmlExporterFactory(trial_renderer=render_html, comparison_renderer=render_comparison_html),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
