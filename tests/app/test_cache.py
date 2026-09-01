import json

from perf_benchmark.app.main import console_main
from perf_benchmark.pipeline.dataset_cache import DatasetCache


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
