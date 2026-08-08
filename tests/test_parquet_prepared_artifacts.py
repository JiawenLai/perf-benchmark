from __future__ import annotations

import json
from pathlib import Path

import duckdb
import openpyxl
import pyarrow as pa
import pyarrow.ipc as ipc
import pyarrow.parquet as parquet
import pytest
from pydantic import ValidationError

from perf_benchmark.application.dataset_preparation import prepare_application_dataset
from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.config.models import (
    DatasetConfig,
    FirstSelectorPluginConfig,
    FixedConcurrencyConfig,
    SelectionConfigModel,
)
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.pipeline.prepared_workload import PreparedWorkloadArtifact


def _source_row(index: int) -> dict[str, object]:
    return {
        "id": f"request-{index:05d}",
        "token_name": f"user-{index % 7}",
        "created": f"2026-08-07T10:{index % 60:02d}:00Z",
        "usage": {"prompt_tokens": index + 1, "completion_tokens": 1},
        "messages": [{"role": "user", "content": f"prompt {index}"}],
    }


def test_fixed_dataset_loader_scans_json_csv_and_parquet_in_bounded_arrow_batches(
    tmp_path: Path,
) -> None:
    sources = []
    jsonl = tmp_path / "records.jsonl"
    jsonl.write_text(
        "\n".join(json.dumps({"id": index}) for index in range(5)) + "\n",
        encoding="utf-8",
    )
    sources.append(jsonl)
    csv = tmp_path / "records.csv"
    csv.write_text("id\n0\n1\n2\n3\n4\n", encoding="utf-8")
    sources.append(csv)
    columnar = tmp_path / "records.parquet"
    parquet.write_table(pa.table({"id": tuple(range(5))}), columnar)
    sources.append(columnar)

    for source in sources:
        batches = tuple(DatasetLoader(batch_rows=2, batch_bytes=128).load(source))
        assert sum(len(batch.records) for batch in batches) == 5
        assert max(len(batch.records) for batch in batches) <= 2


def test_fixed_dataset_loader_scans_arrow_ipc_and_xlsx(
    tmp_path: Path,
) -> None:
    arrow_path = tmp_path / "records.arrow"
    with pa.OSFile(str(arrow_path), "wb") as sink:
        with ipc.new_file(sink, pa.schema((pa.field("id", pa.int64()),))) as writer:
            writer.write_table(pa.table({"id": tuple(range(5))}))

    xlsx_path = tmp_path / "records.xlsx"
    workbook = openpyxl.Workbook(write_only=True)
    sheet = workbook.create_sheet()
    sheet.append(("id",))
    for index in range(5):
        sheet.append((index,))
    workbook.save(xlsx_path)

    for source in (arrow_path, xlsx_path):
        batches = tuple(DatasetLoader(batch_rows=2, batch_bytes=128).load(source))
        assert sum(len(batch.records) for batch in batches) == 5
        assert max(len(batch.records) for batch in batches) <= 2


@pytest.mark.parametrize("retired", ["loader", "loader_settings"])
def test_dataset_configuration_does_not_expose_a_loader_selection_layer(
    tmp_path: Path, retired: str
) -> None:
    values = {"path": tmp_path / "records.jsonl", "work_dir": tmp_path / "work"}
    values[retired] = "custom" if retired == "loader" else {"format": "json"}

    with pytest.raises(ValidationError, match=retired):
        DatasetConfig.model_validate(values)


def test_prepared_dataset_and_selected_workload_are_complete_parquet_artifacts(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records.jsonl"
    source.write_text(
        "\n".join(json.dumps(_source_row(index)) for index in range(5)) + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "work",
        ingest_batch_rows=2,
        ingest_batch_bytes=4096,
    )
    prepared = prepare_application_dataset(
        dataset, FixedConcurrencyConfig(concurrency=1)
    )
    reference = prepared.reference
    assert reference is not None
    assert set(path.name for path in reference.location.iterdir()) == set(
        PreparedDatasetStore.ARTIFACT_NAMES
    )
    assert reference.record_format == "parquet"
    canonical_schema = parquet.ParquetFile(
        reference.location / PreparedDatasetStore.CANONICAL_NAME
    ).schema_arrow
    assert pa.types.is_struct(canonical_schema.field("model_input").type)
    assert len(tuple(PreparedDatasetStore.open_records(reference))) == 5
    assert len(tuple(PreparedDatasetStore.open_candidates(reference))) == 5
    source.unlink()

    selection = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(selectors=(FirstSelectorPluginConfig(limit=2),)),
        required_units=2,
    ).apply(prepared, "run")
    workload = Path(selection.prepared_store_uri)
    assert set(path.name for path in workload.iterdir()) == {
        PreparedWorkloadArtifact.UNITS_NAME,
        PreparedWorkloadArtifact.TURNS_NAME,
        PreparedWorkloadArtifact.METADATA_NAME,
    }
    metadata = PreparedWorkloadArtifact.validate(workload)
    assert metadata["selection_id"] == selection.selection_id
    with duckdb.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM read_parquet(?)",
            (str(workload / PreparedWorkloadArtifact.UNITS_NAME),),
        ).fetchone()[0] == 2


def test_large_prepared_dataset_materializes_fixed_size_row_groups_and_selected_only_units(
    tmp_path: Path,
) -> None:
    source = tmp_path / "large.jsonl"
    source.write_text(
        "\n".join(json.dumps(_source_row(index)) for index in range(2500)) + "\n",
        encoding="utf-8",
    )
    prepared = prepare_application_dataset(
        DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
            ingest_batch_rows=64,
            ingest_batch_bytes=64 * 1024,
        ),
        FixedConcurrencyConfig(concurrency=1),
    )
    reference = prepared.reference
    assert reference is not None
    canonical = parquet.ParquetFile(
        reference.location / PreparedDatasetStore.CANONICAL_NAME
    )
    assert canonical.metadata.num_rows == 2500
    assert max(
        canonical.metadata.row_group(index).num_rows
        for index in range(canonical.metadata.num_row_groups)
    ) <= 512

    selection = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(selectors=(FirstSelectorPluginConfig(limit=3),)),
        required_units=3,
    ).apply(prepared, "large-run")
    units = parquet.ParquetFile(
        Path(selection.prepared_store_uri) / PreparedWorkloadArtifact.UNITS_NAME
    )
    assert units.metadata.num_rows == 3
