"""huggingface Loader Plugin owns Hub load path (TDD seam)."""

from __future__ import annotations

import inspect


def test_huggingface_loader_factory_lives_in_plugin_package() -> None:
    from perf_benchmark.datasets.preparation.loaders import LoaderCatalog

    definition = next(
        item for item in LoaderCatalog.discover().all() if item.name == "huggingface"
    )
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith("perf_benchmark.plugins.loader.huggingface")


def test_huggingface_load_implementation_lives_in_plugin_package() -> None:
    from perf_benchmark.plugins.loader.huggingface import decode

    assert callable(decode.load_huggingface_batches)
    module = inspect.getmodule(decode.load_huggingface_batches)
    assert module is not None
    assert module.__name__ == "perf_benchmark.plugins.loader.huggingface.decode"
