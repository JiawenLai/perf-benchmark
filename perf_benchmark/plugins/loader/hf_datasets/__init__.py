from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import urlparse

from platformdirs import user_cache_path

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import DatasetSource
from perf_benchmark.pipeline.datasets import PreparedDatasetSource, resolve_local_files
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import batch_policy

_BUILDERS = {"text", "csv", "json", "parquet", "arrow"}
_SUFFIXES = {
    "text": frozenset({".txt"}),
    "csv": frozenset({".csv", ".tsv"}),
    "json": frozenset({".json", ".jsonl", ".ndjson"}),
    "parquet": frozenset({".parquet"}),
    "arrow": frozenset({".arrow"}),
}


class HFDatasetsLoader:
    async def open(self, run: Run, ctx: StageContext) -> DatasetSource:
        del run
        dataset = ctx.settings.get("dataset")
        split = ctx.settings.get("split")
        if not isinstance(dataset, str) or not dataset:
            raise ValueError("hf-datasets dataset is required")
        if not isinstance(split, str) or not split:
            raise ValueError("hf-datasets split is required")
        load_kwargs = ctx.settings.get("load_kwargs", {})
        if not isinstance(load_kwargs, dict):
            raise TypeError("hf-datasets load_kwargs must be an object")
        forbidden = {
            "cache_dir", "data_files", "keep_in_memory", "split", "streaming"
        }.intersection(load_kwargs)
        if forbidden:
            raise ValueError(
                "hf-datasets load_kwargs cannot override: "
                + ", ".join(sorted(forbidden))
            )
        data_files = _data_files(
            dataset, ctx.settings.get("data_files"), ctx.base_dir
        )
        cache_dir = _cache_dir(ctx.settings.get("cache_dir"), ctx.base_dir)
        prepared = await asyncio.to_thread(
            _load_dataset,
            _local_dataset_path(dataset, ctx.base_dir),
            data_files,
            split,
            cache_dir,
            load_kwargs,
        )
        return PreparedDatasetSource(prepared, batch_policy(ctx.run.config), ctx)


def _load_dataset(
    dataset: str,
    data_files: object,
    split: str,
    cache_dir: Path,
    load_kwargs: dict,
):
    import datasets

    datasets.disable_progress_bars()
    cache_dir.mkdir(parents=True, exist_ok=True)
    if data_files is None and Path(dataset).is_dir():
        try:
            loaded = datasets.load_from_disk(str(dataset), keep_in_memory=False)
        except FileNotFoundError:
            loaded = datasets.load_dataset(
                dataset,
                split=split,
                cache_dir=str(cache_dir),
                keep_in_memory=False,
                **load_kwargs,
            )
    else:
        loaded = datasets.load_dataset(
            dataset,
            data_files=data_files,
            split=split,
            cache_dir=str(cache_dir),
            keep_in_memory=False,
            **load_kwargs,
        )
    if not isinstance(loaded, datasets.Dataset):
        raise TypeError("hf-datasets loader requires one prepared Dataset split")
    if len(loaded) == 0:
        raise ValueError("dataset is empty")
    return loaded


def _cache_dir(value: object, base_dir: Path) -> Path:
    if value is None:
        return user_cache_path("perf-benchmark") / "datasets"
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else (base_dir / path).resolve()


def _local_dataset_path(dataset: str, base_dir: Path) -> str:
    if dataset in _BUILDERS or urlparse(dataset).scheme:
        return dataset
    path = Path(dataset).expanduser()
    candidate = path if path.is_absolute() else base_dir / path
    return str(candidate.resolve()) if candidate.exists() else dataset


def _data_files(dataset: str, value: object, base_dir: Path) -> object:
    if dataset not in _BUILDERS:
        return value
    if not isinstance(value, (str, list, tuple)):
        raise ValueError("hf-datasets data_files is required for a file builder")
    requested = (value,) if isinstance(value, str) else tuple(value)
    remote = [item for item in requested if isinstance(item, str) and urlparse(item).scheme]
    local = [item for item in requested if isinstance(item, str) and not urlparse(item).scheme]
    if len(remote) + len(local) != len(requested):
        raise TypeError("hf-datasets data_files must contain paths")
    resolved = list(remote)
    if local:
        resolved.extend(
            str(path)
            for path in resolve_local_files(
                local, base_dir=base_dir, suffixes=_SUFFIXES[dataset]
            )
        )
    return resolved


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "hf-datasets",
        "loader",
        HFDatasetsLoader,
        "Prepare cached local or Hugging Face datasets and iterate Arrow batches",
    ))


__all__ = ["HFDatasetsLoader", "register"]
