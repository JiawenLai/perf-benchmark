"""modelscope Loader Plugin owns Hub load path (TDD seam)."""

from __future__ import annotations

import inspect


def test_modelscope_loader_factory_lives_in_plugin_package() -> None:
    from perf_benchmark.datasets.preparation.loaders import LoaderCatalog

    definition = next(
        item for item in LoaderCatalog.discover().all() if item.name == "modelscope"
    )
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith("perf_benchmark.plugins.loader.modelscope")


def test_modelscope_load_implementation_lives_in_plugin_package() -> None:
    from perf_benchmark.plugins.loader.modelscope import decode

    assert callable(decode.load_modelscope_batches)
    module = inspect.getmodule(decode.load_modelscope_batches)
    assert module is not None
    assert module.__name__ == "perf_benchmark.plugins.loader.modelscope.decode"
