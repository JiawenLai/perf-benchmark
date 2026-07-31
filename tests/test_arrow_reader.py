from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.datasets.pipeline.composition import build_dataset_components
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.io.readers import ArrowReader


pa = pytest.importorskip("pyarrow")
ipc = pytest.importorskip("pyarrow.ipc")


def _write_arrow(path: Path, ids: list[str], *, stream: bool) -> None:
    table = pa.table({"id": ids, "value": list(range(len(ids)))})
    with pa.OSFile(str(path), "wb") as sink:
        factory = ipc.new_stream if stream else ipc.new_file
        with factory(sink, table.schema) as writer:
            writer.write_table(table, max_chunksize=len(ids))


@pytest.mark.parametrize("stream", [False, True])
def test_arrow_reader_supports_file_and_stream_ipc(tmp_path: Path, stream: bool) -> None:
    source = tmp_path / ("stream.arrow" if stream else "file.arrow")
    _write_arrow(source, [f"row-{index}" for index in range(7)], stream=stream)
    reader = ArrowReader(batch_rows=2)

    records = list(reader.read(source))

    assert [record.value["id"] for record in records] == [f"row-{index}" for index in range(7)]
    assert records[-1].source_ref == f"{source}:row-7"
    assert reader.max_batch_rows_seen == 2


def test_arrow_reader_scans_directory_shards_in_name_order(tmp_path: Path) -> None:
    source = tmp_path / "saved-dataset"
    source.mkdir()
    _write_arrow(source / "data-00002.arrow", ["second"], stream=True)
    _write_arrow(source / "data-00001.arrow", ["first"], stream=True)
    (source / "state.json").write_text("{}", encoding="utf-8")

    records = list(ArrowReader(batch_rows=4).read(source))

    assert [record.value["id"] for record in records] == ["first", "second"]


def test_arrow_format_is_routed_by_application(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=tmp_path / "data.arrow",
        reader={"kind": "arrow"},
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    config = config.model_copy(update={"ingest_batch_rows": 3})
    workload = FixedConcurrencyConfig(concurrency=1)
    reader = build_dataset_components(resolve_dataset_assembly_plan(config, workload)).reader

    assert isinstance(reader, ArrowReader)
    assert reader.batch_rows == 3
