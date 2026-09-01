import json

from perf_benchmark.app.main import console_main
from perf_benchmark.pipeline.dataset_cache import CACHE_FORMAT_VERSION, DatasetCache


def test_cache_clear_reports_removed_entries(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(DatasetCache, "default_root", staticmethod(lambda: tmp_path))
    entry = tmp_path / "entries" / "cached"
    entry.mkdir(parents=True)
    (entry / "part-00000.arrow").write_bytes(b"cached")
    (entry / "complete").touch()

    assert console_main(["cache", "clear"]) == 0

    output = json.loads(capsys.readouterr().out)
    assert output == {
        "removed_entries": 1,
        "removed_bytes": 6,
        "skipped_active_entries": 0,
        "cache_directory": str(tmp_path),
    }
    assert not entry.exists()


def test_cache_clear_uses_configured_directory(tmp_path, capsys) -> None:
    configured = tmp_path / "configured-cache"
    root = configured / f"v{CACHE_FORMAT_VERSION}"
    cache = DatasetCache(root)
    entry = cache.entries / "cached"
    entry.mkdir()
    (entry / "part-00000.arrow").write_bytes(b"cached")
    (entry / "complete").touch()
    config = tmp_path / "benchmark.yaml"
    config.write_text(
        "streaming:\n"
        "  dataset_cache_directory: configured-cache\n"
        "  dataset_cache_max_bytes: 12MiB\n"
    )

    assert console_main(["cache", "clear", "--config", str(config)]) == 0

    output = json.loads(capsys.readouterr().out)
    assert output == {
        "removed_entries": 1,
        "removed_bytes": 6,
        "skipped_active_entries": 0,
        "cache_directory": str(root.resolve()),
    }
    assert not entry.exists()
