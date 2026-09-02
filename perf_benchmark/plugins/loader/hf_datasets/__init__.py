from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import urlparse

import multiprocess
import orjson
from platformdirs import user_cache_path

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import DatasetSource
from perf_benchmark.pipeline.datasets import (
    PreparedDatasetSource,
    resolve_local_files,
)
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry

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
        batch_rows = int(ctx.settings.get("batch_rows", 128))
        return PreparedDatasetSource(prepared, batch_rows, ctx)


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
    object_files = _json_object_files(dataset, data_files)
    if object_files is not None:
        from datasets.data_files import DataFilesList

        _use_forkserver()
        files = DataFilesList.from_local_or_remote(
            [str(path) for path in object_files]
        )
        features = _json_object_features(datasets, object_files[0])
        loaded = datasets.Dataset.from_generator(
            _generate_json_objects,
            features=features,
            gen_kwargs={"files": files, "columns": tuple(features)},
            cache_dir=str(cache_dir),
            keep_in_memory=False,
            num_proc=min(8, len(files)),
            split=split,
        )
    elif data_files is None and Path(dataset).is_dir():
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


def _json_object_files(dataset: str, data_files: object) -> tuple[Path, ...] | None:
    if dataset != "json" or not isinstance(data_files, list) or not data_files:
        return None
    paths = tuple(Path(value) for value in data_files if not urlparse(str(value)).scheme)
    if len(paths) != len(data_files) or any(path.suffix.lower() != ".json" for path in paths):
        return None
    markers = {_first_non_whitespace(path) for path in paths}
    if markers == {"{"}:
        return paths
    if "{" in markers:
        raise ValueError("local JSON data_files cannot mix object and array documents")
    return None


def _first_non_whitespace(path: Path) -> str:
    with path.open(encoding="utf-8") as stream:
        while True:
            value = stream.read(1)
            if not value:
                raise ValueError(f"JSON file is empty: {path}")
            if not value.isspace():
                return value


def _generate_json_objects(files, columns):
    for path in files:
        record = _read_json_object(Path(path))
        if set(record) != set(columns):
            raise ValueError(
                f"JSON object files must have identical top-level fields: {path}"
            )
        yield record


def _use_forkserver() -> None:
    if multiprocess.get_start_method(allow_none=True) != "forkserver":
        multiprocess.set_start_method("forkserver", force=True)


def _json_object_features(datasets, path: Path):
    record = _read_json_object(path)
    return datasets.Features({
        name: _json_feature(datasets, value)
        for name, value in record.items()
    })


def _json_feature(datasets, value: object):
    if value is None or isinstance(value, (dict, list)):
        return datasets.Json()
    if isinstance(value, bool):
        return datasets.Value("bool")
    if isinstance(value, int):
        return datasets.Value("int64")
    if isinstance(value, float):
        return datasets.Value("float64")
    if isinstance(value, str):
        return datasets.Value("string")
    raise TypeError(f"unsupported top-level JSON value: {type(value).__name__}")


def _read_json_object(path: Path) -> dict[str, object]:
    record = orjson.loads(path.read_bytes())
    if not isinstance(record, dict):
        raise TypeError(f"JSON object file must contain one object: {path}")
    return record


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
