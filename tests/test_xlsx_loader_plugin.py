"""xlsx Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

import inspect
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderCatalog
from perf_benchmark.datasets.preparation.profile_contract import source_values


def test_xlsx_loader_factory_lives_in_plugin_package() -> None:
    definition = next(item for item in LoaderCatalog.discover().all() if item.name == "xlsx")
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith("perf_benchmark.plugins.loader.xlsx")


def test_xlsx_loader_plugin_decodes_rows(tmp_path: Path) -> None:
    import openpyxl

    source = tmp_path / "rows.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(("id", "prompt"))
    sheet.append(("a", "one"))
    sheet.append(("b", "two"))
    workbook.save(source)
    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))
    assert loader.name == "xlsx"
    rows = [
        source_values(batch, index)
        for batch in batches
        for index in range(batch.records.num_rows)
    ]
    assert rows == [
        {"id": "a", "prompt": "one"},
        {"id": "b", "prompt": "two"},
    ]


def test_xlsx_load_implementation_lives_in_plugin_package() -> None:
    from perf_benchmark.plugins.loader.xlsx import decode

    assert callable(decode.load_xlsx_batches)
    module = inspect.getmodule(decode.load_xlsx_batches)
    assert module is not None
    assert module.__name__ == "perf_benchmark.plugins.loader.xlsx.decode"
