from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins.executor.openai_chat import register as register_executor
from perf_benchmark.plugins.exporter.console import register as register_exporter
from perf_benchmark.plugins.loader.duckdb_json import register as register_duckdb_json
from perf_benchmark.plugins.loader.excel import register as register_excel
from perf_benchmark.plugins.loader.hf_datasets import register as register_hf_datasets
from perf_benchmark.plugins.metrics.standard import register as register_metrics
from perf_benchmark.plugins.normalization.embedding import register as register_embedding
from perf_benchmark.plugins.normalization.gsm8k import register as register_gsm8k
from perf_benchmark.plugins.normalization.longalpaca import register as register_longalpaca
from perf_benchmark.plugins.normalization.longbench_v1 import register as register_longbench
from perf_benchmark.plugins.normalization.openai_messages import register as register_openai_messages
from perf_benchmark.plugins.normalization.openqa import register as register_normalization
from perf_benchmark.plugins.normalization.rerank import register as register_rerank
from perf_benchmark.plugins.normalization.sharegpt import register as register_sharegpt
from perf_benchmark.plugins.saver.sqlite import register as register_saver
from perf_benchmark.plugins.scheduler.closed_loop import register as register_scheduler
from perf_benchmark.plugins.scheduler.sweep_concurrency import (
    register as register_sweep_scheduler,
)
from perf_benchmark.plugins.selector.token_length import register as register_selector


def register_plugins(registry: StageRegistry) -> None:
    register_hf_datasets(registry)
    register_duckdb_json(registry)
    register_excel(registry)
    register_normalization(registry)
    register_gsm8k(registry)
    register_openai_messages(registry)
    register_longbench(registry)
    register_sharegpt(registry)
    register_longalpaca(registry)
    register_embedding(registry)
    register_rerank(registry)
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
