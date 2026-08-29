"""Bottleneck analyzer Catalog Plugin over Chassis BaselineAnalyzer."""

from typing import Mapping

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.plugins.observation.contract import ObservationPlugin
from perf_benchmark.plugins.observation.bottleneck_analyzer.analyzer import BottleneckAnalyzer
from perf_benchmark.results.baseline import BaselineAnalyzer


class BottleneckAnalyzerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    thresholds_pct: Mapping[str, float] = Field(default_factory=dict)


class BottleneckAnalyzerPlugin(ObservationPlugin):
    plugin = "bottleneck-analyzer"
    config_schema = BottleneckAnalyzerConfig
    provides = ("analyzer",)

    def analyze(self, config: BottleneckAnalyzerConfig, database, baseline_set):
        analysis = BaselineAnalyzer(database).analyze(baseline_set)
        return BottleneckAnalyzer(thresholds_pct=config.thresholds_pct).analyze(analysis)


PLUGIN = BottleneckAnalyzerPlugin()
DESCRIPTOR = PLUGIN.descriptor()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "BottleneckAnalyzer",
    "BottleneckAnalyzerConfig",
    "BottleneckAnalyzerPlugin",
    "DESCRIPTOR",
    "PLUGIN",
    "register",
]
