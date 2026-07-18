from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application import _build_reader
from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.readers import DatasetReadError, HuggingFaceReader


def _manifest(tmp_path: Path, **overrides) -> Path:
    data = {
        "dataset": "openai/gsm8k",
        "subset": "main",
        "split": "test",
        "revision": "0123456789abcdef",
        **overrides,
    }
    path = tmp_path / "huggingface-source.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_huggingface_reader_uses_pinned_streaming_dataset(tmp_path: Path) -> None:
    calls = []

    def loader(name, subset, **options):
        calls.append((name, subset, options))
        return iter([{"id": "one"}, {"id": "two"}])

    source = _manifest(tmp_path)
    records = list(HuggingFaceReader(loader=loader).read(source))

    assert [record.value["id"] for record in records] == ["one", "two"]
    assert calls == [
        (
            "openai/gsm8k",
            "main",
            {
                "split": "test",
                "revision": "0123456789abcdef",
                "streaming": True,
            },
        )
    ]
    assert records[1].source_ref == (
        "hf://openai/gsm8k/main/test@0123456789abcdef#row-2"
    )


def test_huggingface_reader_does_not_pull_invalid_tail_before_first_row(
    tmp_path: Path,
) -> None:
    def rows():
        yield {"id": "first"}
        raise RuntimeError("remote tail failed")

    reader = HuggingFaceReader(loader=lambda *args, **kwargs: rows())
    records = iter(reader.read(_manifest(tmp_path)))

    assert next(records).value == {"id": "first"}
    with pytest.raises(RuntimeError, match="remote tail"):
        next(records)


def test_huggingface_manifest_requires_immutable_revision(tmp_path: Path) -> None:
    source = _manifest(tmp_path, revision="")

    with pytest.raises(DatasetReadError, match="revision"):
        list(HuggingFaceReader(loader=lambda *args, **kwargs: ()).read(source))


def test_huggingface_format_is_routed_by_application(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=tmp_path / "source.json",
        format="huggingface",
        work_dir=tmp_path / "work",
    )

    assert isinstance(
        _build_reader(config.format, batch_rows=config.ingest_batch_rows),
        HuggingFaceReader,
    )
