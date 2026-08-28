"""csv Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.preparation.profile_contract import source_values


def test_csv_loader_plugin_decodes_header_rows(tmp_path: Path) -> None:
    source = tmp_path / "rows.csv"
    source.write_text("id,prompt\na,one\nb,two\n", encoding="utf-8")
    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))
    assert loader.name == "csv"
    rows = [
        source_values(batch, index)
        for batch in batches
        for index in range(batch.records.num_rows)
    ]
    assert rows == [
        {"id": "a", "prompt": "one"},
        {"id": "b", "prompt": "two"},
    ]
