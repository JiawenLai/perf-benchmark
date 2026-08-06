from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import CsvReader, ParquetReader, XlsxReader


def _prepare(source: Path, reader, work_dir: Path):
    return DatasetPipeline(
        reader,
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    ).prepare(
        source,
        DatasetPrepareConfig(
            work_dir=work_dir,
            ingest_batch_rows=2,
            ingest_batch_bytes=1024,
        ),
    )


def test_csv_reader_streams_rows_into_prepared_dataset(tmp_path: Path) -> None:
    source = tmp_path / "requests.csv"
    with source.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=("id", "request_body"))
        writer.writeheader()
        for index in range(5):
            writer.writerow(
                {
                    "id": f"request-{index}",
                    "request_body": json.dumps(
                        {"messages": [{"role": "user", "content": str(index)}]}
                    ),
                }
            )

    iterator = CsvReader().read(source)
    assert iter(iterator) is iterator
    prepared = _prepare(source, CsvReader(), tmp_path / "csv-work")

    assert prepared.manifest.unit_count == 5


def test_xlsx_reader_uses_read_only_row_iteration(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    source = tmp_path / "requests.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(("id", "request_body"))
    for index in range(4):
        sheet.append(
            (
                f"request-{index}",
                json.dumps({"messages": [{"role": "user", "content": str(index)}]}),
            )
        )
    workbook.save(source)
    workbook.close()

    prepared = _prepare(source, XlsxReader(), tmp_path / "xlsx-work")

    assert prepared.manifest.unit_count == 4


def test_parquet_reader_uses_bounded_record_batches(tmp_path: Path) -> None:
    pa = pytest.importorskip("pyarrow")
    parquet = pytest.importorskip("pyarrow.parquet")
    source = tmp_path / "requests.parquet"
    parquet.write_table(
        pa.table(
            {
                "id": [f"request-{index}" for index in range(7)],
                "request_body": [
                    json.dumps({"messages": [{"role": "user", "content": str(index)}]})
                    for index in range(7)
                ],
            }
        ),
        source,
        row_group_size=3,
    )
    reader = ParquetReader(batch_rows=2)

    prepared = _prepare(source, reader, tmp_path / "parquet-work")

    assert prepared.manifest.unit_count == 7
    assert reader.max_batch_rows_seen == 2


@pytest.mark.parametrize("reader_kind", ["csv", "xlsx", "parquet"])
def test_dataset_config_infers_streaming_file_formats(
    tmp_path: Path, reader_kind: str
) -> None:
    config = DatasetConfig(
        path=tmp_path / f"data.{reader_kind}",
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )
    plan = resolve_dataset_assembly_plan(config, FixedConcurrencyConfig(concurrency=1))
    assert plan.reader.name == reader_kind
