from __future__ import annotations

from itertools import islice
from pathlib import Path

import pytest

from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.datasets.pipeline.composition import build_dataset_components
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import DatasetReadError, DirectoryReader


def test_directory_reader_streams_files_in_timestamp_order(tmp_path: Path) -> None:
    source = tmp_path / "records"
    source.mkdir()
    (source / "trace_20240102000000.json").write_text('{"id":"later"}', encoding="utf-8")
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
    assert records[0].source_ref.endswith("000001_20240101000000.json:$[0]")
    assert records[-1].source_ref.endswith("trace_20240102000000.json:$")


def test_directory_reader_without_numeric_names_is_lexical_and_reproducible(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records"
    source.mkdir()
    (source / "z-last.json").write_text('{"id":"z"}', encoding="utf-8")
    (source / "a-first.json").write_text('{"id":"a"}', encoding="utf-8")
    (source / "trace_20240101.json").write_text('{"id":"timestamp"}', encoding="utf-8")

    first = [record.value["id"] for record in DirectoryReader().read(source)]
    second = [record.value["id"] for record in DirectoryReader().read(source)]

    assert first == second == ["timestamp", "a", "z"]


def test_directory_reader_external_sort_preserves_unbounded_numeric_key_order(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records"
    source.mkdir()
    names = (
        "20260616160008419118132.json",
        "20260616175101443434.json",
        "00000000000000000000001.json",
    )
    for name in names:
        (source / name).write_text(f'{{"id":"{name}"}}', encoding="utf-8")

    records = list(DirectoryReader().read(source))

    assert [record.value["id"] for record in records] == [names[2], names[1], names[0]]


def test_directory_reader_reproducibly_takes_first_1000_of_10000_records(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records"
    source.mkdir()
    for file_index in reversed(range(10)):
        rows = "".join(
            f'{{"id":"{file_index:02d}-{row_index:04d}"}}\n' for row_index in range(1000)
        )
        (source / f"trace_202401{file_index + 1:02d}.jsonl").write_text(
            rows, encoding="utf-8"
        )

    first = [record.value["id"] for record in islice(DirectoryReader().read(source), 1000)]
    second = [record.value["id"] for record in islice(DirectoryReader().read(source), 1000)]

    assert first == second
    assert first[0] == "00-0000"
    assert first[-1] == "00-0999"


def test_directory_reader_yields_before_opening_invalid_later_file(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records"
    source.mkdir()
    (source / "20240101000000.jsonl").write_text('{"id":"available"}\n', encoding="utf-8")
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
        reader={"kind": "directory"},
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    workload = FixedConcurrencyConfig(concurrency=1)
    reader = build_dataset_components(resolve_dataset_assembly_plan(config, workload)).reader

    assert isinstance(reader, DirectoryReader)


def test_directory_pipeline_hashes_contents_and_rebuilds_after_change(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records"
    source.mkdir()
    item = source / "20240101000000.json"
    item.write_text(
        '{"id":"one","messages":[{"role":"user","content":"first"}]}',
        encoding="utf-8",
    )
    pipeline = DatasetPipeline(
        DirectoryReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    )
    config = DatasetPrepareConfig(work_dir=tmp_path / "work")

    first = pipeline.prepare(source, config)
    item.write_text(
        '{"id":"one","messages":[{"role":"user","content":"changed"}]}',
        encoding="utf-8",
    )
    second = pipeline.prepare(source, config)

    assert first.manifest.unit_count == second.manifest.unit_count == 1
    assert first.snapshot_id != second.snapshot_id
