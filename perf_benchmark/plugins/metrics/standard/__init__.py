import math
import re
from collections.abc import Mapping

from perf_benchmark.plugins import register_plugin
from perf_benchmark.pipeline.contracts.metrics import MetricCapability, MetricsCapabilities
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.windows import WINDOW_ORDER
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend


def parse_settings(settings: dict) -> dict:
    unknown = set(settings) - {"memory_limit", "temp_directory", "steady"}
    if unknown:
        raise ValueError(f"unknown standard metrics setting: {sorted(unknown)[0]}")
    memory = settings.get("memory_limit", "512MB")
    if not isinstance(memory, str) or not re.fullmatch(r"[1-9][0-9]*(?:KB|MB|GB)", memory.upper()):
        raise ValueError("metrics memory_limit must use KB, MB or GB")
    temporary = settings.get("temp_directory")
    if temporary is not None and (not isinstance(temporary, str) or not temporary):
        raise ValueError("metrics temp_directory must be a non-empty path")
    steady = settings.get("steady", {})
    if not isinstance(steady, dict):
        raise ValueError("metrics steady settings must be an object")
    unknown_steady = set(steady) - {"min_ratio", "min_duration_s"}
    if unknown_steady:
        raise ValueError(f"unknown metrics steady setting: {sorted(unknown_steady)[0]}")
    ratio = steady.get("min_ratio", 0.9)
    duration = steady.get("min_duration_s", 1.0)
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not math.isfinite(ratio):
        raise ValueError("steady.min_ratio must be in (0, 1]")
    if not 0 < ratio <= 1:
        raise ValueError("steady.min_ratio must be in (0, 1]")
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not math.isfinite(duration)
        or duration <= 0
    ):
        raise ValueError("steady.min_duration_s must be finite and positive")
    parsed = {"memory_limit": memory.upper(), "steady": {"min_ratio": float(ratio), "min_duration_s": float(duration)}}
    if temporary is not None:
        parsed["temp_directory"] = temporary
    return parsed


@register_plugin(
    stage="metrics",
    name="standard",
    description="Run-level five-window metrics and repetition aggregates",
    settings_parser=parse_settings,
)
class StandardMetrics:
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    def describe(self) -> MetricsCapabilities:
        return MetricsCapabilities(
            tuple(MetricCapability(d.name, d.unit, d.statistics) for d in METRIC_CATALOG.values()),
            WINDOW_ORDER,
        )

    def create_backend(self, *, seed: int) -> StandardMetricsBackend:
        return StandardMetricsBackend(self.settings, seed=seed)


__all__ = ["StandardMetrics", "parse_settings"]
