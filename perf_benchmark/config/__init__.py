from importlib import import_module


def __getattr__(name: str):
    loader = import_module("perf_benchmark.config.loader")
    if hasattr(loader, name):
        return getattr(loader, name)
    models = import_module("perf_benchmark.config.models")
    return getattr(models, name)
