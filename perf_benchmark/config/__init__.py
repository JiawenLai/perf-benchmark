from importlib import import_module


def __getattr__(name: str):
    for module_name in (
        "perf_benchmark.config.loader",
        "perf_benchmark.config.benchmark_definition",
        "perf_benchmark.config.models",
    ):
        module = import_module(module_name)
        if hasattr(module, name):
            return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
