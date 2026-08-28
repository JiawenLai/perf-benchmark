"""jsonl Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.preparation.profile_contract import source_values


def test_jsonl_loader_plugin_decodes_newline_delimited_rows(tmp_path: Path) -> None:
    source = tmp_path / "rows.jsonl"
    source.write_text(
        '{"id":"a","prompt":"one"}\n{"id":"b","prompt":"two"}\n',
        encoding="utf-8",
    )
    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))
    assert loader.name == "jsonl"
    assert loader.version == "1"
    assert loader.last_acquired is not None
    assert loader.last_acquired.provider == "local"
    rows = [
        source_values(batch, index)
        for batch in batches
        for index in range(batch.records.num_rows)
    ]
    assert rows == [
        {"id": "a", "prompt": "one"},
        {"id": "b", "prompt": "two"},
    ]
