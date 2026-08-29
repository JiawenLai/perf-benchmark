"""arrow Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.preparation.profile_contract import source_values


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
