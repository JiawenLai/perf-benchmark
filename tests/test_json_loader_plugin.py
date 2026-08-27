"""json Loader Plugin owns physical decode (TDD seam)."""

from __future__ import annotations

import inspect
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderCatalog
from perf_benchmark.datasets.preparation.profile_contract import source_values


def test_json_loader_factory_lives_in_plugin_package() -> None:
    definition = next(item for item in LoaderCatalog.discover().all() if item.name == "json")
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith("perf_benchmark.plugins.loader.json")


def test_json_loader_plugin_decodes_object_array(tmp_path: Path) -> None:
    source = tmp_path / "rows.json"
    source.write_text('[{"id":"a","prompt":"one"},{"id":"b","prompt":"two"}]\n', encoding="utf-8")
    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))
    assert loader.name == "json"
    rows = [
        source_values(batch, index)
        for batch in batches
        for index in range(batch.records.num_rows)
    ]
    assert rows == [
        {"id": "a", "prompt": "one"},
        {"id": "b", "prompt": "two"},
    ]


def test_json_scan_implementation_lives_in_plugin_package() -> None:
    from perf_benchmark.plugins.loader.json import decode

    assert callable(decode.scan_json_window)
    module = inspect.getmodule(decode.scan_json_window)
    assert module is not None
    assert module.__name__ == "perf_benchmark.plugins.loader.json.decode"
