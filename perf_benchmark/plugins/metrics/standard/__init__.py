from perf_benchmark.pipeline.contracts.stages import MetricsPlugin
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend


@register_plugin(
    stage="metrics",
    name="standard",
    description="Run-level five-window metrics and repetition aggregates",
)
class StandardMetrics(MetricsPlugin):
    def create_backend(self, settings):
        return StandardMetricsBackend(settings)
