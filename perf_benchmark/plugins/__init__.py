from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins.builtin import register as register_builtins
from perf_benchmark.plugins.discovery import load_entrypoints


def create_registry() -> StageRegistry:
    registry = StageRegistry()
    register_builtins(registry)
    load_entrypoints(registry)
    return registry


__all__ = ["create_registry"]
