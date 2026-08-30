from perf_benchmark.hooks.registry import HookRegistry, HookSpec


def create_registry() -> HookRegistry:
    registry = HookRegistry()
    from perf_benchmark.hooks.discovery import load_entrypoints
    load_entrypoints(registry)
    return registry


__all__ = ["HookRegistry", "HookSpec", "create_registry"]
