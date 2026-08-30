from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins.builtin.executor.openai_chat import register as register_executor
from perf_benchmark.plugins.builtin.exporter.console import register as register_exporter
from perf_benchmark.plugins.builtin.loader.openqa_jsonl import register as register_loader
from perf_benchmark.plugins.builtin.metrics.standard import register as register_metrics
from perf_benchmark.plugins.builtin.normalization.openqa import register as register_normalization
from perf_benchmark.plugins.builtin.saver.sqlite import register as register_saver
from perf_benchmark.plugins.builtin.scheduler.closed_loop import register as register_scheduler
from perf_benchmark.plugins.builtin.scheduler.sweep_concurrency import register as register_sweep_scheduler
from perf_benchmark.plugins.builtin.selector.token_length import register as register_selector


def register(registry: StageRegistry) -> None:
    register_loader(registry)
    register_normalization(registry)
    register_selector(registry)
    register_executor(registry)
    register_scheduler(registry)
    register_sweep_scheduler(registry)
    register_metrics(registry)
    register_saver(registry)
    register_exporter(registry)


__all__ = ["register"]
