from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.datasets.pipeline.composition import resolve_dataset_format


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("one.json", "json"),
        ("many.jsonl", "jsonl"),
        ("rows.csv", "csv"),
        ("rows.xlsx", "xlsx"),
        ("rows.parquet", "parquet"),
        ("rows.arrow", "arrow"),
    ],
)
def test_local_dataset_format_is_inferred_from_existing_file(
    tmp_path: Path, name: str, expected: str
) -> None:
    source = tmp_path / name
    source.touch()

    assert resolve_dataset_format(source, "auto") == expected


def test_local_dataset_directory_is_inferred(tmp_path: Path) -> None:
    source = tmp_path / "dataset"
    source.mkdir()

    assert resolve_dataset_format(source, "auto") == "directory"


def test_auto_format_rejects_unknown_suffix_and_missing_source(tmp_path: Path) -> None:
    unknown = tmp_path / "data.bin"
    unknown.touch()
    with pytest.raises(ValueError, match="cannot infer dataset format"):
        resolve_dataset_format(unknown, "auto")
    with pytest.raises(ValueError, match="does not exist"):
        resolve_dataset_format(tmp_path / "missing.jsonl", "auto")


def test_explicit_format_does_not_probe_source() -> None:
    assert resolve_dataset_format(None, "huggingface") == "huggingface"
