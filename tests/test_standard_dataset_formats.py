from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.ipc as ipc
import pyarrow.parquet as parquet
import pytest

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.preparation.loaders import LoaderError


_ROW = {
    "id": "request-1",
    "question": "2+2?",
    "answer": "4",
}


def _write_source(tmp_path: Path, physical_format: str) -> Path:
    if physical_format == "json-object":
        path = tmp_path / "one.json"
        path.write_text(json.dumps(_ROW), encoding="utf-8")
        return path
    if physical_format == "json-array":
        path = tmp_path / "array.json"
        path.write_text(json.dumps([_ROW]), encoding="utf-8")
        return path
    if physical_format == "jsonl":
        path = tmp_path / "rows.jsonl"
        path.write_text(json.dumps(_ROW) + "\n", encoding="utf-8")
        return path
    if physical_format == "csv":
        path = tmp_path / "rows.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=("id", "question", "answer"))
            writer.writeheader()
            writer.writerow(_ROW)
        return path
    if physical_format == "xlsx":
        openpyxl = pytest.importorskip("openpyxl")
        path = tmp_path / "rows.xlsx"
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(("id", "question", "answer"))
        sheet.append(("request-1", "2+2?", "4"))
        workbook.save(path)
        workbook.close()
        return path
    table = pa.Table.from_pylist([_ROW])
    if physical_format == "parquet":
        path = tmp_path / "rows.parquet"
        parquet.write_table(table, path)
        return path
    path = tmp_path / "rows.arrow"
    with pa.OSFile(str(path), "wb") as sink, ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table)
    return path


@pytest.mark.parametrize(
    "physical_format",
    ("json-object", "json-array", "jsonl", "csv", "xlsx", "parquet", "arrow"),
)
def test_standard_file_format_reaches_arrow_prepared_lifecycle(
    tmp_path: Path, physical_format: str
) -> None:
    source = _write_source(tmp_path, physical_format)
    dataset = DatasetConfig(
        path=source,
        profile="gsm8k",
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.normalized_count == 1
        assert prepared.manifest.unit_count == 1
        assert prepared.manifest.diagnostics.data_plane == "canonical-sqlite"


def test_explicit_format_selects_one_recursive_scope_from_mixed_directory(
    tmp_path: Path,
) -> None:
    source = tmp_path / "snapshot"
    (source / "nested").mkdir(parents=True)
    (source / "nested" / "one.json").write_text(json.dumps(_ROW), encoding="utf-8")
    (source / "ignored.csv").write_text("id\nignored\n", encoding="utf-8")
    dataset = DatasetConfig(
        path=source,
        loader_settings={"format": "json"},
        profile="gsm8k",
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.unit_count == 1


def test_recursive_homogeneous_directory_is_one_selection_scope(tmp_path: Path) -> None:
    source = tmp_path / "snapshot"
    (source / "a" / "b").mkdir(parents=True)
    for relative, request_id in (("root.json", "root"), ("a/b/nested.json", "nested")):
        path = source / relative
        path.write_text(
            json.dumps({**_ROW, "id": request_id}),
            encoding="utf-8",
        )

    with PreparedDatasetScope.acquire(
        DatasetConfig(
            path=source,
            profile="gsm8k",
            work_dir=tmp_path / "work",
        ),
        FixedConcurrencyConfig(concurrency=1),
    ) as prepared:
        assert prepared.manifest.raw_count == 2
        assert prepared.manifest.unit_count == 2


def test_mixed_directory_requires_explicit_physical_format(tmp_path: Path) -> None:
    source = tmp_path / "mixed"
    source.mkdir()
    (source / "row.json").write_text(json.dumps(_ROW), encoding="utf-8")
    (source / "row.csv").write_text("id,question,answer\nrequest-2,q,a\n", encoding="utf-8")

    with pytest.raises(LoaderError, match="multiple dataset formats"):
        with PreparedDatasetScope.acquire(
            DatasetConfig(
                path=source,
                profile="gsm8k",
                work_dir=tmp_path / "work",
            ),
            FixedConcurrencyConfig(concurrency=1),
        ):
            pass


def test_recursive_json_preserves_optional_fields_and_heterogeneous_content(
    tmp_path: Path,
) -> None:
    source = tmp_path / "heterogeneous"
    source.mkdir()
    rows = (
        {
            "id": "string-content",
            "messages": [{"role": "user", "content": "plain"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "token_name": "user-1",
            "created": "2026-08-07T00:00:00Z",
        },
        {
            "id": "array-content",
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "structured"}],
                    }
                ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "token_name": "user-2",
            "created": "2026-08-07T00:00:01Z",
        },
    )
    for index, row in enumerate(rows):
        (source / f"{index}.json").write_text(json.dumps(row), encoding="utf-8")

    with PreparedDatasetScope.acquire(
        DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        FixedConcurrencyConfig(concurrency=1),
    ) as prepared:
        assert prepared.manifest.raw_count == 2
        assert prepared.manifest.normalized_count == 2
        assert prepared.manifest.rejected_count == 0


def test_installed_huggingface_sdk_is_tried_before_local_format_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "rows.jsonl"
    source.write_text(json.dumps(_ROW) + "\n", encoding="utf-8")
    calls = []

    def load_dataset(builder, **options):
        calls.append((builder, options))
        return iter((_ROW,))

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(__version__="5.0-test", load_dataset=load_dataset),
    )
    dataset = DatasetConfig(
        path=source,
        profile="gsm8k",
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.source_provenance["provider"] == "huggingface"
        assert prepared.manifest.source_provenance["layout"] == "standard-files"

    assert calls == [
        (
            "json",
            {
                "data_files": [str(source.resolve())],
                "streaming": True,
            },
        )
    ]


def test_local_format_reader_records_physical_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "datasets", None)
    monkeypatch.setitem(sys.modules, "modelscope", None)
    source = _write_source(tmp_path, "jsonl")

    with PreparedDatasetScope.acquire(
        DatasetConfig(
            path=source,
            profile="gsm8k",
            work_dir=tmp_path / "work",
        ),
        FixedConcurrencyConfig(concurrency=1),
    ) as prepared:
        provenance = prepared.manifest.source_provenance

    assert provenance["provider"] == "local"
    assert provenance["layout"] == "standard-files"
    assert provenance["format"] == "jsonl"
    assert provenance["loader"] == "jsonl"
    assert len(provenance["artifact_identity"]) == 64
