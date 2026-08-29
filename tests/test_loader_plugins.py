from pathlib import Path

import pytest

from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderError
from perf_benchmark.plugins.host.registry import plugin_registry


def test_common_registry_owns_one_plugin_per_loader() -> None:
    names = {item.name for item in plugin_registry().all("loader")}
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


def test_loader_creates_missing_parent_directory(tmp_path: Path) -> None:
    source = tmp_path / "corpus" / "nested" / "rows.jsonl"
    with pytest.raises(LoaderError, match="does not exist"):
        tuple(DatasetLoader().load(source))
    assert source.parent.is_dir()
    assert not source.exists()


def test_loader_explains_dataset_plugin_used_as_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(LoaderError, match="openqa-dataset") as raised:
        tuple(DatasetLoader().load("openqa-dataset"))
    assert "not a file" in str(raised.value)
