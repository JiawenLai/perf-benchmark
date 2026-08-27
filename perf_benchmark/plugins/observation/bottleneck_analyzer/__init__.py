"""Bottleneck analyzer Catalog Plugin over Chassis BaselineAnalyzer."""

from typing import Mapping

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.plugins.observation.bottleneck_analyzer.analyzer import BottleneckAnalyzer
from perf_benchmark.plugins.observation.common import ObservationPluginFactory, observation_descriptor
from perf_benchmark.results.baseline import BaselineAnalyzer


class BottleneckAnalyzerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    thresholds_pct: Mapping[str, float] = Field(default_factory=dict)


def _analyze(config: BottleneckAnalyzerConfig, database, baseline_set):
    analysis = BaselineAnalyzer(database).analyze(baseline_set)
    return BottleneckAnalyzer(thresholds_pct=config.thresholds_pct).analyze(analysis)


DESCRIPTOR = observation_descriptor(
    "bottleneck-analyzer",
    BottleneckAnalyzerConfig,
    "analyzer",
    ObservationPluginFactory(analyze=_analyze),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = ["DESCRIPTOR", "BottleneckAnalyzer", "BottleneckAnalyzerConfig", "register"]
