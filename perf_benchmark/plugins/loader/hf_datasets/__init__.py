from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from urllib.parse import urlparse

import pyarrow as pa

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.datasets import ThreadedDatasetSource, resolve_local_files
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
    def __init__(self, dataset, data_files, split, cache_dir, reader_rows) -> None:
        self.dataset = dataset
        self.data_files = data_files
        self.split = split
        self.cache_dir = cache_dir
        self.reader_rows = reader_rows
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


class HFDatasetsLoader:
    async def open(self, run: Run, ctx: StageContext) -> ThreadedDatasetSource:
        del run
        dataset = ctx.settings.get("dataset")
        split = ctx.settings.get("split")
        if not isinstance(dataset, str) or not dataset:
            raise ValueError("hf-datasets dataset is required")
        if not isinstance(split, str) or not split:
            raise ValueError("hf-datasets split is required")
        data_files = _data_files(dataset, ctx.settings.get("data_files"), ctx.base_dir)
        _, _, temp_root = streaming_settings(ctx.run.config)
        if temp_root is not None:
            temp_root.mkdir(parents=True, exist_ok=True)
        cache_dir = Path(tempfile.mkdtemp(
            prefix="perf-benchmark-hf-",
            dir=str(temp_root) if temp_root is not None else None,
        ))
        policy = batch_policy(ctx.run.config)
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


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "hf-datasets", "loader", HFDatasetsLoader, "1",
        "Stream common local and Hugging Face datasets as Arrow batches",
    ))


__all__ = ["HFDatasetsLoader", "register"]
