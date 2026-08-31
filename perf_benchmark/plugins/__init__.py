from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins.executor.openai_chat import register as register_executor
from perf_benchmark.plugins.exporter.console import register as register_exporter
from perf_benchmark.plugins.loader.openqa_jsonl import register as register_loader
from perf_benchmark.plugins.metrics.standard import register as register_metrics
from perf_benchmark.plugins.normalization.openqa import register as register_normalization
from perf_benchmark.plugins.saver.sqlite import register as register_saver
from perf_benchmark.plugins.scheduler.closed_loop import register as register_scheduler
from perf_benchmark.plugins.scheduler.sweep_concurrency import (
    register as register_sweep_scheduler,
)
from perf_benchmark.plugins.selector.token_length import register as register_selector


def register_plugins(registry: StageRegistry) -> None:
    register_loader(registry)
    register_normalization(registry)
    register_selector(registry)
    register_executor(registry)
    register_scheduler(registry)
    register_sweep_scheduler(registry)
    register_metrics(registry)
    register_saver(registry)
    register_exporter(registry)


def create_registry() -> StageRegistry:
    registry = StageRegistry()
    register_plugins(registry)
    return registry


__all__ = ["create_registry", "register_plugins"]
