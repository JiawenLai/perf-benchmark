from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.core.errors import DatasetSourceChangedError
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import DirectoryReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder


def _row(request_id: str) -> str:
    return json.dumps(
        {
            "id": request_id,
            "messages": [{"role": "user", "content": request_id}],
        }
    )


class _MutatingDirectoryReader(DirectoryReader):
    def __init__(self, mutation) -> None:
        super().__init__()
        self._mutation = mutation
        self._mutated = False

    def read_normalized_batches(self, *args, **kwargs):
        if not self._mutated:
            self._mutated = True
            self._mutation()
        yield from super().read_normalized_batches(*args, **kwargs)


@pytest.mark.parametrize("mutation_kind", ("add", "delete", "modify"))
def test_source_mutation_during_load_fails_atomically(
    tmp_path: Path, mutation_kind: str
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    first = source / "first.json"
    second = source / "second.json"
    first.write_text(_row("first"), encoding="utf-8")
    second.write_text(_row("second"), encoding="utf-8")

    def mutate() -> None:
        if mutation_kind == "add":
            (source / "added.json").write_text(_row("added"), encoding="utf-8")
        elif mutation_kind == "delete":
            second.unlink()
        else:
            first.write_text(_row("first-modified"), encoding="utf-8")

    work_dir = tmp_path / "work"
    pipeline = DatasetPipeline(
        _MutatingDirectoryReader(mutate),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    )

    with pytest.raises(DatasetSourceChangedError) as raised:
        pipeline.prepare(source, DatasetPrepareConfig(work_dir=work_dir))

    assert raised.value.code == "dataset_source_changed"
    assert raised.value.context["source"] == str(source.resolve())
    assert list(work_dir.glob("*.db*")) == []


def test_dataset_diagnostics_record_bounded_hash_and_load_facts(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    for index in range(6):
        (source / f"{index}.json").write_text(_row(str(index)), encoding="utf-8")

    prepared = DatasetPipeline(
        DirectoryReader(),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work"))

    diagnostics = prepared.manifest.diagnostics
    assert diagnostics.source_file_count == 6
    assert diagnostics.source_bytes > 0
    assert diagnostics.hash_duration_s > 0
    assert diagnostics.hash_bytes_per_s > 0
    assert 1 < diagnostics.hash_concurrency <= 6
    assert 1 < diagnostics.load_concurrency <= 6
    assert 0 < diagnostics.batch_rows_high_water <= 500
    assert diagnostics.batch_bytes_high_water > 0
