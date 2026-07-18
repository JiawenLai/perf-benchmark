from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.application import _build_reader
from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.readers import DatasetReadError, DirectoryReader


def test_directory_reader_streams_files_in_timestamp_order(tmp_path: Path) -> None:
    source = tmp_path / "records"
    source.mkdir()
    (source / "trace_20240102000000.json").write_text(
        '{"id":"later"}', encoding="utf-8"
    )
    (source / "000001_20240101000000.json").write_text(
        '[{"id":"first"},{"id":"second"}]', encoding="utf-8"
    )
    (source / ".DS_Store").write_text("ignored", encoding="utf-8")

    records = list(DirectoryReader().read(source))

    assert [record.value["id"] for record in records] == [
        "first",
        "second",
        "later",
    ]
    assert records[0].source_ref.endswith(
        "000001_20240101000000.json:$[0]"
    )
    assert records[-1].source_ref.endswith("trace_20240102000000.json:$")


def test_directory_reader_yields_before_opening_invalid_later_file(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records"
    source.mkdir()
    (source / "20240101000000.jsonl").write_text(
        '{"id":"available"}\n', encoding="utf-8"
    )
    (source / "20240102000000.json").write_text("not-json", encoding="utf-8")
    records = iter(DirectoryReader().read(source))

    assert next(records).value == {"id": "available"}
    with pytest.raises(DatasetReadError):
        list(records)


def test_directory_reader_requires_supported_files(tmp_path: Path) -> None:
    source = tmp_path / "empty"
    source.mkdir()
    (source / "notes.txt").write_text("not a dataset", encoding="utf-8")

    with pytest.raises(DatasetReadError, match="supported dataset files"):
        list(DirectoryReader().read(source))


def test_directory_format_is_routed_by_application(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=tmp_path / "records",
        format="directory",
        work_dir=tmp_path / "work",
    )

    reader = _build_reader(config.format, batch_rows=config.ingest_batch_rows)

    assert isinstance(reader, DirectoryReader)
