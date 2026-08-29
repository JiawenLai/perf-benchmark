"""Host-discovered physical Loader Plugins (not Benchmark Activations)."""

def register_loaders(catalog: object) -> None:
    """Register built-in Loader Plugins onto a catalog with ``register``."""

    from perf_benchmark.plugins.loader.arrow import DEFINITION as arrow
    from perf_benchmark.plugins.loader.csv import DEFINITION as csv
    from perf_benchmark.plugins.loader.huggingface import DEFINITION as huggingface
    from perf_benchmark.plugins.loader.json import DEFINITION as json_loader
    from perf_benchmark.plugins.loader.jsonl import DEFINITION as jsonl
    from perf_benchmark.plugins.loader.modelscope import DEFINITION as modelscope
    from perf_benchmark.plugins.loader.parquet import DEFINITION as parquet
    from perf_benchmark.plugins.loader.xlsx import DEFINITION as xlsx

    for definition in (
        json_loader,
        jsonl,
        csv,
        parquet,
        arrow,
        xlsx,
        huggingface,
        modelscope,
    ):
        catalog.register(definition)


__all__ = ["register_loaders"]
