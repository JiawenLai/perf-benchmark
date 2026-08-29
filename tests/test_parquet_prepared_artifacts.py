from __future__ import annotations

from support import dataset_plugin

import json
import subprocess
import sys
import tracemalloc
from types import ModuleType
from pathlib import Path

import duckdb
import openpyxl
import pyarrow as pa
import pyarrow.ipc as ipc
import pyarrow.parquet as parquet
import pytest
from pydantic import ValidationError

from perf_benchmark.application.preparation.dataset_preparation import (
    prepare_application_dataset,
    resolve_dataset_preparation_route,
)
from perf_benchmark.application.preparation.selection_assembly import configured_selection_assembly
from perf_benchmark.config.models import DatasetConfig
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.datasets.preparation.media import MediaLimits
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.core.models import ContextMode, WorkloadView
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderError
from perf_benchmark.datasets.preparation.prepared_workload import PreparedWorkloadArtifact


def _source_row(index: int) -> dict[str, object]:
    return {
        "id": f"request-{index:05d}",
        "token_name": f"user-{index % 7}",
        "created": f"2026-08-07T10:{index % 60:02d}:00Z",
        "usage": {"prompt_tokens": index + 1, "completion_tokens": 1},
        "messages": [{"role": "user", "content": f"prompt {index}"}],
    }


def _scan_shape(source: Path, *, memory_mb: int = 64) -> tuple[int, int]:
    count = 0
    largest_batch = 0
    loader = DatasetLoader(memory_bytes=memory_mb * 1024 * 1024)
    for batch in loader.load(source):
        assert loader.last_acquired is not None
        assert loader.last_acquired.provider == "local"
        assert batch.context.limits.max_bytes <= memory_mb * 1024 * 1024
        assert batch.context.limits.max_memory_bytes == memory_mb * 1024 * 1024
        count += len(batch.records)
        largest_batch = max(largest_batch, len(batch.records))
    return count, largest_batch


def test_fixed_dataset_loader_scans_json_csv_and_parquet_in_bounded_arrow_batches(
    tmp_path: Path,
) -> None:
    row_count = 2048
    sources = []
    jsonl = tmp_path / "records.jsonl"
    jsonl.write_text(
        "\n".join(json.dumps({"id": index}) for index in range(row_count)) + "\n",
        encoding="utf-8",
    )
    sources.append(jsonl)
    json_array = tmp_path / "records.json"
    json_array.write_text(
        json.dumps([{"id": index} for index in range(row_count)]), encoding="utf-8"
    )
    sources.append(json_array)
    csv = tmp_path / "records.csv"
    csv.write_text(
        "id\n" + "\n".join(str(index) for index in range(row_count)) + "\n",
        encoding="utf-8",
    )
    sources.append(csv)
    columnar = tmp_path / "records.parquet"
    parquet.write_table(pa.table({"id": tuple(range(row_count))}), columnar)
    sources.append(columnar)

    for source in sources:
        count, largest_batch = _scan_shape(source)
        assert count == row_count
        assert 0 < largest_batch < row_count


def test_fixed_dataset_loader_scans_arrow_ipc_and_xlsx(
    tmp_path: Path,
) -> None:
    row_count = 2048
    arrow_path = tmp_path / "records.arrow"
    with pa.OSFile(str(arrow_path), "wb") as sink:
        with ipc.new_file(sink, pa.schema((pa.field("id", pa.int64()),))) as writer:
            writer.write_table(pa.table({"id": tuple(range(row_count))}))

    xlsx_path = tmp_path / "records.xlsx"
    workbook = openpyxl.Workbook(write_only=True)
    sheet = workbook.create_sheet()
    sheet.append(("id",))
    for index in range(row_count):
        sheet.append((index,))
    workbook.save(xlsx_path)

    for source in (arrow_path, xlsx_path):
        count, largest_batch = _scan_shape(source)
        assert count == row_count
        assert 0 < largest_batch < row_count


def test_arrow_loader_rejects_a_wide_row_before_python_materialization(
    tmp_path: Path,
) -> None:
    source = tmp_path / "wide.arrow"
    with pa.OSFile(str(source), "wb") as sink:
        with ipc.new_file(sink, pa.schema((pa.field("text", pa.string()),))) as writer:
            writer.write_table(pa.table({"text": ("x" * 8192,)}))

    with pytest.raises(LoaderError, match="exceeds"):
        next(DatasetLoader(memory_bytes=1024).load(source))


def test_remote_loader_records_revision_when_present_and_allows_omission(monkeypatch) -> None:
    calls = []
    datasets = ModuleType("datasets")

    def load_dataset(repository, **options):
        calls.append((repository, options))
        return ({"id": index} for index in range(3))

    datasets.load_dataset = load_dataset
    monkeypatch.setitem(sys.modules, "datasets", datasets)

    loader = DatasetLoader(memory_bytes=64 * 1024 * 1024)
    batches = list(loader.load("hf://owner/dataset@deadbeef"))
    assert calls == [
        (
            "owner/dataset",
            {"revision": "deadbeef", "split": "train", "streaming": True},
        )
    ]
    assert sum(len(batch.records) for batch in batches) == 3
    assert loader.last_acquired is not None
    assert loader.last_acquired.resolved_revision == "deadbeef"

    calls.clear()
    unpinned = DatasetLoader(memory_bytes=64 * 1024 * 1024)
    batches = list(unpinned.load("hf://owner/dataset"))
    assert calls == [("owner/dataset", {"split": "train", "streaming": True})]
    assert sum(len(batch.records) for batch in batches) == 3
    assert unpinned.last_acquired is not None
    assert unpinned.last_acquired.resolved_revision is None


def test_loader_python_memory_is_bounded_by_batches_not_dataset_size(
    tmp_path: Path,
) -> None:
    peaks = []
    for count in (128, 8192):
        source = tmp_path / f"memory-{count}.jsonl"
        source.write_text(
            "\n".join(json.dumps({"id": index, "text": "x" * 64}) for index in range(count))
            + "\n",
            encoding="utf-8",
        )
        tracemalloc.start()
        loaded, largest_batch = _scan_shape(source, memory_mb=128)
        assert loaded == count
        assert largest_batch > 0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peaks.append(peak)

    assert peaks[1] <= peaks[0] + 2 * 1024 * 1024


def test_mixed_directory_requires_explicit_format_and_reads_only_matches(
    tmp_path: Path,
) -> None:
    source = tmp_path / "mixed"
    source.mkdir()
    (source / "b.csv").write_text("id\ncsv\n", encoding="utf-8")
    (source / "a.jsonl").write_text('{"id":"json"}\n', encoding="utf-8")

    with pytest.raises(LoaderError, match="multiple formats"):
        tuple(DatasetLoader().load(source))

    batches = tuple(DatasetLoader(format="jsonl").load(source))
    assert [value.as_py() for batch in batches for value in batch.records.column("id")] == [
        "json"
    ]


def test_directory_snapshot_change_during_loading_is_terminal(tmp_path: Path) -> None:
    source = tmp_path / "changing"
    source.mkdir()
    (source / "a.jsonl").write_text(
        "\n".join(json.dumps({"id": index}) for index in range(512)) + "\n",
        encoding="utf-8",
    )
    batches = DatasetLoader(memory_bytes=128 * 1024 * 1024).load(source)

    next(batches)
    (source / "b.jsonl").write_text('{"id":"late"}\n', encoding="utf-8")

    with pytest.raises(LoaderError, match="changed during loading"):
        tuple(batches)


def test_loader_derives_file_parallelism_from_budget_and_keeps_source_order(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records"
    source.mkdir()
    expected = []
    for prefix in ("c", "a", "b", "h", "d", "g", "e", "f"):
        values = [f"{prefix}-{index:03d}" for index in range(256)]
        (source / f"{prefix}.jsonl").write_text(
            "\n".join(json.dumps({"id": value}) for value in values) + "\n",
            encoding="utf-8",
        )
    for prefix in sorted(("c", "a", "b", "h", "d", "g", "e", "f")):
        expected.extend(f"{prefix}-{index:03d}" for index in range(256))

    loader = DatasetLoader(memory_bytes=128 * 1024 * 1024)
    batches = tuple(loader.load(source))

    assert loader.last_plan is not None
    assert loader.last_plan.file_count == 8
    assert 1 <= loader.last_plan.file_concurrency <= 8
    assert loader.last_plan.file_window >= loader.last_plan.file_concurrency
    assert loader.last_plan.batch_bytes <= 128 * 1024 * 1024
    assert [
        value.as_py() for batch in batches for value in batch.records.column("id")
    ] == expected


@pytest.mark.qualification
def test_end_to_end_native_memory_is_bounded_by_batches_and_selected_demand(
    tmp_path: Path,
) -> None:
    peaks = []
    worker = """
import resource
import sys
from pathlib import Path
from perf_benchmark.application.preparation.dataset_preparation import prepare_application_dataset, resolve_dataset_preparation_route
from perf_benchmark.application.preparation.selection_assembly import configured_selection_assembly
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext
from perf_benchmark.plugins.host.registry import plugin_registry
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig
from perf_benchmark.datasets.preparation.media import MediaLimits
source, work, selections = map(Path, sys.argv[1:])
dataset = plugin_registry().create(
    "dataset",
    "openai-messages-dataset",
    {"path": source, "work_dir": work},
    context=DefinitionCompileContext(work / "facts.sqlite"),
)
workload = FixedConcurrencyConfig(concurrency=1)
prepared = prepare_application_dataset(
    dataset.provider.config,
    workload,
    global_seed=2024,
    route=resolve_dataset_preparation_route(dataset.provider, workload),
    dataset_identity=dataset.manifest(),
)
selection_service = configured_selection_assembly(
    selections,
    SelectionConfigModel(),
    required_units=3,
    media_limits=MediaLimits(),
)
selection_service.materialize(prepared, selection_service.select(prepared, "memory-run"))
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
"""
    for count in (128, 8192):
        source = tmp_path / f"native-memory-{count}.jsonl"
        source.write_text(
            "\n".join(json.dumps(_source_row(index)) for index in range(count)) + "\n",
            encoding="utf-8",
        )
        completed = subprocess.run(
            (
                sys.executable,
                "-c",
                worker,
                str(source),
                str(tmp_path / f"native-work-{count}"),
                str(tmp_path / f"native-selections-{count}"),
            ),
            check=True,
            capture_output=True,
            text=True,
        )
        peaks.append(int(completed.stdout.strip()))

    bytes_per_rss_unit = 1 if sys.platform == "darwin" else 1024
    peak_bytes = [value * bytes_per_rss_unit for value in peaks]
    assert max(peak_bytes) <= 384 * 1024 * 1024
    assert peak_bytes[1] - peak_bytes[0] <= 128 * 1024 * 1024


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
    dataset = dataset_plugin('openai-messages-dataset', 
        path=source,
                work_dir=tmp_path / "work",
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    prepared = prepare_application_dataset(
        dataset.provider.config,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(dataset.provider, workload),
        dataset_identity=dataset.manifest(),
    )
    reference = prepared.reference
    assert set(path.name for path in reference.location.iterdir()) == set(
        PreparedDatasetStore.ARTIFACT_NAMES
    )
    assert reference.record_format == "parquet"
    canonical_schema = parquet.ParquetFile(
        reference.location / PreparedDatasetStore.CANONICAL_NAME
    ).schema_arrow
    model_input_type = canonical_schema.field("model_input").type
    assert pa.types.is_struct(model_input_type)
    assert pa.types.is_list(model_input_type.field("chat_messages").type)
    content_type = model_input_type.field("chat_messages").type.value_type.field("content").type
    assert pa.types.is_list(content_type)
    assert pa.types.is_struct(content_type.value_type)
    metadata_type = canonical_schema.field("metadata").type
    assert pa.types.is_list(metadata_type)
    assert pa.types.is_struct(metadata_type.value_type)
    assert len(tuple(PreparedDatasetStore.open_records(reference))) == 5
    assert len(
        tuple(
            PreparedDatasetStore.open_candidates(
                reference, WorkloadConstruction(WorkloadView.REQUEST)
            )
        )
    ) == 5
    source.unlink()

    selection_service = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(
            minimum_input_tokens=1,
        ),
        required_units=2,
        media_limits=MediaLimits(),
    )
    selection = selection_service.materialize(
        prepared, selection_service.select(prepared, "run")
    )
    assert not list((tmp_path / "selections").glob("selection-*"))
    token_indexes = tuple((prepared.reference.location / "candidate-token-index").iterdir())
    assert len(token_indexes) == 1
    assert {path.name for path in token_indexes[0].iterdir()} == {
        "facts.parquet",
        "metadata.json",
    }
    workload = Path(selection.prepared_workload.store_uri)
    assert set(path.name for path in workload.iterdir()) == {
        PreparedWorkloadArtifact.UNITS_NAME,
        PreparedWorkloadArtifact.TURNS_NAME,
        PreparedWorkloadArtifact.METADATA_NAME,
    }
    assert PreparedWorkloadArtifact.TURNS_NAME == "turns.arrow"
    metadata = PreparedWorkloadArtifact.validate(workload)
    assert metadata["turn_batch_rows"] == PreparedWorkloadArtifact.BATCH_ROWS
    assert metadata["selection_id"] == selection.selection_id
    assert metadata["selection"] == {
        "config": json.loads(selection.manifest.config_json),
        "eligible_count": selection.manifest.eligible_count,
        "measured_count": selection.manifest.measured_count,
        "policy_diagnostics": [
            dict(item) for item in selection.manifest.policy_diagnostics
        ],
        "policy_identity": selection.manifest.policy_identity,
        "required_count": selection.manifest.required_count,
        "selected_count": selection.manifest.selected_count,
        "selected_ids_hash": selection.manifest.selected_ids_hash,
        "warmup_count": selection.manifest.warmup_count,
    }
    with duckdb.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM read_parquet(?)",
            (str(workload / PreparedWorkloadArtifact.UNITS_NAME),),
        ).fetchone()[0] == 2
    units = parquet.ParquetFile(workload / PreparedWorkloadArtifact.UNITS_NAME)
    try:
        assert units.metadata.num_row_groups == units.metadata.num_rows == 2
    finally:
        units.close()


def test_prepared_workload_rejects_an_arrow_batch_above_the_runtime_bound(
    tmp_path: Path,
) -> None:
    workload = tmp_path / "oversized-turn-batch"
    workload.mkdir()
    unit = {
        "rank": 0,
        "unit_id": "unit",
        "kind": "session",
        "group_key": "session",
        "user_key": None,
        "historical_start_ns": None,
        "input_tokens": None,
        "output_tokens": None,
        "turn_offset": 0,
        "turn_count": PreparedWorkloadArtifact.BATCH_ROWS + 1,
        "serialized_bytes": 1,
        "metadata_json": "{}",
    }
    parquet.write_table(
        pa.Table.from_pylist([unit], schema=PreparedWorkloadArtifact.UNIT_SCHEMA),
        workload / PreparedWorkloadArtifact.UNITS_NAME,
    )
    turns = [
        {
            "ordinal": index,
            "turn_id": f"turn-{index}",
            "source_request_id": f"request-{index}",
            "created_ns": None,
            "completed_ns": None,
            "input_tokens": None,
            "output_tokens": None,
            "request_json": "{}",
            "metadata_json": "{}",
        }
        for index in range(PreparedWorkloadArtifact.BATCH_ROWS + 1)
    ]
    with pa.OSFile(str(workload / PreparedWorkloadArtifact.TURNS_NAME), "wb") as sink:
        with ipc.new_file(sink, PreparedWorkloadArtifact.TURN_SCHEMA) as writer:
            writer.write_batch(
                pa.RecordBatch.from_pylist(
                    turns, schema=PreparedWorkloadArtifact.TURN_SCHEMA
                )
            )
    context_mode = ContextMode.RECORDED_SNAPSHOT
    (workload / PreparedWorkloadArtifact.METADATA_NAME).write_text(
        json.dumps(
            {
                "schema_version": PreparedWorkloadArtifact.SCHEMA_VERSION,
                "artifact_identity": "invalid-after-structural-validation",
                "context_mode": context_mode.value,
                "turn_shape": context_mode.turn_shape,
                "unit_count": 1,
                "turn_count": len(turns),
                "turn_batch_rows": PreparedWorkloadArtifact.BATCH_ROWS,
            }
        ),
        encoding="utf-8",
    )
    metadata = json.loads(
        (workload / PreparedWorkloadArtifact.METADATA_NAME).read_text(encoding="utf-8")
    )
    metadata["artifact_identity"] = PreparedWorkloadArtifact._identity(workload, metadata)
    (workload / PreparedWorkloadArtifact.METADATA_NAME).write_text(
        json.dumps(metadata), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="Turn batch size is invalid"):
        PreparedWorkloadArtifact.validate(workload)


@pytest.mark.qualification
def test_large_prepared_dataset_materializes_fixed_size_row_groups_and_selected_only_units(
    tmp_path: Path,
) -> None:
    source = tmp_path / "large.jsonl"
    source.write_text(
        "\n".join(json.dumps(_source_row(index)) for index in range(2500)) + "\n",
        encoding="utf-8",
    )
    dataset = dataset_plugin('openai-messages-dataset', 
        path=source,
                work_dir=tmp_path / "work",
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    prepared = prepare_application_dataset(
        dataset.provider.config,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(dataset.provider, workload),
        dataset_identity=dataset.manifest(),
    )
    reference = prepared.reference
    canonical = parquet.ParquetFile(
        reference.location / PreparedDatasetStore.CANONICAL_NAME
    )
    assert canonical.metadata.num_rows == 2500
    assert max(
        canonical.metadata.row_group(index).num_rows
        for index in range(canonical.metadata.num_row_groups)
    ) <= 512

    selection_service = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(),
        required_units=3,
        media_limits=MediaLimits(),
    )
    selection = selection_service.materialize(
        prepared, selection_service.select(prepared, "large-run")
    )
    units = parquet.ParquetFile(
        Path(selection.prepared_workload.store_uri) / PreparedWorkloadArtifact.UNITS_NAME
    )
    assert units.metadata.num_rows == 3
