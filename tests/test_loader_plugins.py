from pathlib import Path

from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderCatalog


def test_loader_catalog_registers_one_plugin_per_format() -> None:
    catalog = LoaderCatalog.discover()
    names = {item.name for item in catalog.all()}
    assert names == {
        "json",
        "jsonl",
        "csv",
        "parquet",
        "arrow",
        "xlsx",
        "huggingface",
        "modelscope",
    }


def test_loader_dispatch_uses_jsonl_plugin_identity(tmp_path: Path) -> None:
    source = tmp_path / "rows.jsonl"
    source.write_text('{"id":1}\n', encoding="utf-8")
    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))
    assert batches
    assert loader.name == "jsonl"
    assert loader.version == "1"
    assert loader.last_acquired is not None
    assert loader.last_acquired.provider == "local"
