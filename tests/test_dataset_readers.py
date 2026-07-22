from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.datasets.io.readers import DatasetReadError, JsonArrayReader, JsonlReader


def test_jsonl_reader_is_lazy(tmp_path: Path) -> None:
    path = tmp_path / "records.jsonl"
    path.write_text('{"id":"first"}\nnot-json\n', encoding="utf-8")
    records = iter(JsonlReader().read(path))

    assert next(records).value == {"id": "first"}
    with pytest.raises(DatasetReadError, match="line 2"):
        next(records)


def test_jsonl_reader_tracks_source_reference(write_jsonl) -> None:
    path = write_jsonl("records.jsonl", [{"id": 1}, {"id": 2}])

    records = list(JsonlReader().read(path))

    assert [record.source_ref for record in records] == [
        f"{path}:1",
        f"{path}:2",
    ]


def test_json_array_reader_streams_top_level_array(tmp_path: Path) -> None:
    path = tmp_path / "records.json"
    path.write_text('[{"id":1},{"id":2}]', encoding="utf-8")

    records = list(JsonArrayReader().read(path))

    assert [record.value["id"] for record in records] == [1, 2]
