"""parquet Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

import inspect
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderCatalog
from perf_benchmark.datasets.preparation.profile_contract import source_values


def test_parquet_loader_factory_lives_in_plugin_package() -> None:
    definition = next(
        item for item in LoaderCatalog.discover().all() if item.name == "parquet"
    )
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith("perf_benchmark.plugins.loader.parquet")


def test_parquet_loader_plugin_decodes_rows(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    source = tmp_path / "rows.parquet"
    table = pa.table({"id": ["a", "b"], "prompt": ["one", "two"]})
    pq.write_table(table, source)
    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))
    assert loader.name == "parquet"
    rows = [
        source_values(batch, index)
        for batch in batches
        for index in range(batch.records.num_rows)
    ]
    assert rows == [
        {"id": "a", "prompt": "one"},
        {"id": "b", "prompt": "two"},
    ]


def test_parquet_scan_implementation_lives_in_plugin_package() -> None:
    from perf_benchmark.plugins.loader.parquet import decode

    assert callable(decode.scan_parquet_window)
    module = inspect.getmodule(decode.scan_parquet_window)
    assert module is not None
    assert module.__name__ == "perf_benchmark.plugins.loader.parquet.decode"
