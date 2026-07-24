from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.io.readers import DatasetReadError, HuggingFaceReader
from perf_benchmark.datasets.pipeline.composition import (
    build_dataset_components,
    resolve_dataset_config,
)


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
    assert records[1].source_ref == ("hf://openai/gsm8k/main/test@0123456789abcdef#row-2")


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
        build_dataset_components(config, FixedConcurrencyConfig(concurrency=1)).reader,
        HuggingFaceReader,
    )


def test_inline_huggingface_source_materializes_stable_internal_descriptor(
    tmp_path: Path,
) -> None:
    config = DatasetConfig(
        format="huggingface",
        huggingface={
            "dataset": "openai/gsm8k",
            "subset": "main",
            "split": "test",
            "revision": "0123456789abcdef",
        },
        work_dir=tmp_path / "work",
    )

    first = resolve_dataset_config(config)
    second = resolve_dataset_config(config)

    assert first.path == second.path
    assert first.path is not None
    assert first.path.parent == tmp_path / "work" / "sources"
    assert json.loads(first.path.read_text(encoding="utf-8")) == {
        "dataset": "openai/gsm8k",
        "revision": "0123456789abcdef",
        "split": "test",
        "subset": "main",
    }


def test_inline_and_legacy_huggingface_sources_have_equivalent_reader_input(
    tmp_path: Path,
) -> None:
    inline = resolve_dataset_config(
        DatasetConfig(
            format="huggingface",
            huggingface={
                "dataset": "openai/gsm8k",
                "subset": "main",
                "split": "test",
                "revision": "0123456789abcdef",
            },
            work_dir=tmp_path / "work",
        )
    )
    legacy = _manifest(tmp_path)

    assert inline.path is not None
    assert json.loads(inline.path.read_text(encoding="utf-8")) == json.loads(
        legacy.read_text(encoding="utf-8")
    )
