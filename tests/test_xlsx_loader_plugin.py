"""xlsx Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.preparation.profile_contract import source_values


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
