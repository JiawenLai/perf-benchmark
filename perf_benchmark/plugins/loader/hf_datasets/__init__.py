from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from urllib.parse import urlparse

import pyarrow as pa
import pyarrow.csv as pa_csv
import pyarrow.json as pa_json
import pyarrow.parquet as pa_parquet

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import DatasetSource
from perf_benchmark.pipeline.datasets import (
    LocalDatasetPlan,
    LocalDatasetSource,
    SyncBatchBackend,
    ThreadedDatasetSource,
    resolve_local_files,
)
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import batch_policy, streaming_settings

_BUILDERS = {"text", "csv", "json", "parquet", "arrow"}
_SUFFIXES = {
    "text": frozenset({".txt"}),
    "csv": frozenset({".csv", ".tsv"}),
    "json": frozenset({".jsonl", ".ndjson"}),
    "parquet": frozenset({".parquet"}),
    "arrow": frozenset({".arrow"}),
}


class _HFDatasetsBackend:
    def __init__(
        self,
        dataset,
        data_files,
        split,
        cache_dir,
        reader_rows,
        features=None,
    ) -> None:
        self.dataset = dataset
        self.data_files = data_files
        self.split = split
        self.cache_dir = cache_dir
        self.reader_rows = reader_rows
        self.features = features
        self.iterator = None
        self.first: pa.Table | None = None

    def open(self) -> pa.Schema:
        import datasets

        datasets.disable_progress_bars()
        loaded = datasets.load_dataset(
            path=self.dataset,
            data_files=self.data_files,
            split=self.split,
            streaming=True,
            cache_dir=str(self.cache_dir),
            features=self.features,
        )
        if not isinstance(loaded, datasets.IterableDataset):
            raise TypeError("hf-datasets loader requires one streaming split")
        self.iterator = iter(
            loaded.with_format("arrow").iter(batch_size=self.reader_rows)
        )
        try:
            first = next(self.iterator)
        except StopIteration as exc:
            raise ValueError("dataset is empty") from exc
        if not isinstance(first, pa.Table):
            raise TypeError("Hugging Face dataset did not produce an Arrow table")
        self.first = first
        return first.schema

    def next_batch(self) -> pa.Table | None:
        if self.first is not None:
            value = self.first
            self.first = None
            return value
        assert self.iterator is not None
        try:
            value = next(self.iterator)
        except StopIteration:
            return None
        if not isinstance(value, pa.Table):
            raise TypeError("Hugging Face dataset did not produce an Arrow table")
        return value

    def close(self) -> None:
        close = getattr(self.iterator, "close", None)
        if close is not None:
            close()
        shutil.rmtree(self.cache_dir, ignore_errors=True)


class _HFDatasetsPlan:
    def __init__(
        self,
        dataset: str,
        files: tuple[Path, ...],
        split: str,
        reader_rows: int,
        temporary_root: Path | None,
    ) -> None:
        self.dataset = dataset
        self.files = files
        self.split = split
        self.reader_rows = reader_rows
        self.temporary_root = temporary_root
        self.features = None

    def infer_schema(self) -> pa.Schema:
        schemas = [_infer_file_schema(self.dataset, path) for path in self.files]
        schema = pa.unify_schemas(schemas, promote_options="permissive")
        import datasets

        self.features = datasets.Features.from_arrow_schema(schema)
        return schema

    def open_shard(
        self,
        files: tuple[Path, ...],
        schema: pa.Schema,
        memory_bytes: int,
    ) -> SyncBatchBackend:
        del schema, memory_bytes
        if self.features is None:
            raise RuntimeError("Hugging Face schema was not inferred")
        return self._backend(files, features=self.features)

    def _backend(self, files: tuple[Path, ...], features=None) -> _HFDatasetsBackend:
        if self.temporary_root is not None:
            self.temporary_root.mkdir(parents=True, exist_ok=True)
        cache_dir = Path(tempfile.mkdtemp(
            prefix="perf-benchmark-hf-",
            dir=str(self.temporary_root) if self.temporary_root is not None else None,
        ))
        return _HFDatasetsBackend(
            self.dataset,
            [str(path) for path in files],
            self.split,
            cache_dir,
            self.reader_rows,
            features,
        )


class HFDatasetsLoader:
    async def open(self, run: Run, ctx: StageContext) -> DatasetSource:
        del run
        dataset = ctx.settings.get("dataset")
        split = ctx.settings.get("split")
        if not isinstance(dataset, str) or not dataset:
            raise ValueError("hf-datasets dataset is required")
        if not isinstance(split, str) or not split:
            raise ValueError("hf-datasets split is required")
        data_files = _data_files(dataset, ctx.settings.get("data_files"), ctx.base_dir)
        _, _, temp_root = streaming_settings(ctx.run.config)
        policy = batch_policy(ctx.run.config)
        local_files = _all_local_files(dataset, data_files)
        if local_files is not None:
            plan = _HFDatasetsPlan(
                dataset,
                local_files,
                split,
                policy.reader_batch_rows,
                temp_root,
            )
            return await LocalDatasetSource.open(
                LocalDatasetPlan(
                    source_kind="hf-datasets",
                    files=local_files,
                    identity={"builder": dataset, "split": split},
                    infer_schema=plan.infer_schema,
                    open_shard=plan.open_shard,
                ),
                ctx,
            )
        if temp_root is not None:
            temp_root.mkdir(parents=True, exist_ok=True)
        cache_dir = Path(tempfile.mkdtemp(
            prefix="perf-benchmark-hf-",
            dir=str(temp_root) if temp_root is not None else None,
        ))
        source = ThreadedDatasetSource(
            _HFDatasetsBackend(dataset, data_files, split, cache_dir, policy.reader_batch_rows),
            policy,
            ctx,
            source_kind="hf-datasets",
        )
        try:
            await source.start()
        except BaseException:
            await source.close()
            raise
        return source


def _data_files(dataset: str, value: object, base_dir: Path) -> object:
    if dataset not in _BUILDERS:
        return value
    if not isinstance(value, (str, list, tuple)):
        raise ValueError("hf-datasets data_files is required for a file builder")
    requested = (value,) if isinstance(value, str) else tuple(value)
    if not all(isinstance(item, str) and item for item in requested):
        raise TypeError("hf-datasets data_files must contain paths")
    remote = [item for item in requested if urlparse(item).scheme]
    local = [item for item in requested if not urlparse(item).scheme]
    resolved: list[str] = list(remote)
    if local:
        files = resolve_local_files(local, base_dir=base_dir, suffixes=_SUFFIXES[dataset])
        resolved.extend(str(path) for path in files)
    return resolved


def _all_local_files(dataset: str, data_files: object) -> tuple[Path, ...] | None:
    if dataset not in _BUILDERS or not isinstance(data_files, list):
        return None
    if not all(isinstance(item, str) and not urlparse(item).scheme for item in data_files):
        return None
    return tuple(Path(item) for item in data_files)


def _infer_file_schema(dataset: str, path: Path) -> pa.Schema:
    if dataset == "text":
        return pa.schema([pa.field("text", pa.string())])
    if dataset == "parquet":
        return pa_parquet.read_schema(path)
    if dataset == "csv":
        options = (
            pa_csv.ParseOptions(delimiter="\t")
            if path.suffix.lower() == ".tsv"
            else None
        )
        return pa_csv.open_csv(path, parse_options=options).schema
    if dataset == "json":
        return pa_json.open_json(path).schema
    if dataset == "arrow":
        with path.open("rb") as stream:
            try:
                return pa.ipc.open_file(stream).schema
            except pa.ArrowInvalid:
                stream.seek(0)
                return pa.ipc.open_stream(stream).schema
    raise ValueError("unsupported local Hugging Face builder")


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "hf-datasets", "loader", HFDatasetsLoader,
        "Stream common local and Hugging Face datasets as Arrow batches",
    ))


__all__ = ["HFDatasetsLoader", "register"]
