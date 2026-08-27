"""arrow Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

import inspect
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderCatalog
from perf_benchmark.datasets.preparation.profile_contract import source_values


def test_arrow_loader_factory_lives_in_plugin_package() -> None:
    definition = next(item for item in LoaderCatalog.discover().all() if item.name == "arrow")
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith("perf_benchmark.plugins.loader.arrow")


def test_arrow_loader_plugin_decodes_rows(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.ipc as ipc

    source = tmp_path / "rows.arrow"
    table = pa.table({"id": ["a", "b"], "prompt": ["one", "two"]})
    with pa.OSFile(str(source), "wb") as sink:
        with ipc.new_file(sink, table.schema) as writer:
            writer.write_table(table)
    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))
    assert loader.name == "arrow"
    rows = [
        source_values(batch, index)
        for batch in batches
        for index in range(batch.records.num_rows)
    ]
    assert rows == [
        {"id": "a", "prompt": "one"},
        {"id": "b", "prompt": "two"},
    ]


def test_arrow_load_implementation_lives_in_plugin_package() -> None:
    from perf_benchmark.plugins.loader.arrow import decode

    assert callable(decode.load_arrow_batches)
    module = inspect.getmodule(decode.load_arrow_batches)
    assert module is not None
    assert module.__name__ == "perf_benchmark.plugins.loader.arrow.decode"
