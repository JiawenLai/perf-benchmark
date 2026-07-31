from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from perf_benchmark.core.plugins import PluginBinding
_SUFFIX_FORMATS = {
    ".json": "json",
    ".jsonl": "jsonl",
    ".csv": "csv",
    ".xlsx": "xlsx",
    ".parquet": "parquet",
    ".arrow": "arrow",
}


@dataclass(frozen=True, slots=True)
class DatasetComponents:
    reader: object
    normalizer: object
    builder: object
    bindings: tuple[PluginBinding, ...]
    transforms: tuple[object, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolvedDatasetPlan:
    reader: PluginBinding
    adapter: PluginBinding
    transforms: tuple[PluginBinding, ...]
    builder: PluginBinding

    @property
    def bindings(self) -> tuple[PluginBinding, ...]:
        return (self.reader, self.adapter, *self.transforms, self.builder)

    @classmethod
    def from_bindings(cls, bindings) -> ResolvedDatasetPlan:
        grouped = {
            category: tuple(item for item in bindings if item.category == category)
            for category in (
                "dataset-reader",
                "record-adapter",
                "dataset-transform",
                "workload-builder",
            )
        }
        try:
            (reader,) = grouped["dataset-reader"]
            (adapter,) = grouped["record-adapter"]
            (builder,) = grouped["workload-builder"]
        except ValueError as error:
            raise ValueError(
                "resolved dataset plan requires exactly one reader, adapter, and builder"
            ) from error
        return cls(reader, adapter, grouped["dataset-transform"], builder)


def resolve_dataset_format(path: str | Path | None, configured_format: str) -> str:
    if configured_format != "auto":
        return configured_format
    if path is None:
        raise ValueError("dataset.path is required when format='auto'")
    source = Path(path)
    if source.is_dir():
        return "directory"
    if source.is_file():
        try:
            return _SUFFIX_FORMATS[source.suffix.lower()]
        except KeyError as error:
            supported = ", ".join(sorted(_SUFFIX_FORMATS))
            raise ValueError(
                f"cannot infer dataset format from {source}; supported suffixes: {supported}"
            ) from error
    raise ValueError(f"cannot infer dataset format because source does not exist: {source}")


def build_dataset_components(
    plan: ResolvedDatasetPlan,
) -> DatasetComponents:
    reader = plan.reader.factory()
    adapter = plan.adapter.factory()
    if adapter.wrap_reader is not None:
        reader = adapter.wrap_reader(reader)
    transforms = tuple(binding.factory() for binding in plan.transforms)
    builder = plan.builder.factory()
    return DatasetComponents(
        reader,
        adapter.normalizer,
        builder,
        plan.bindings,
        transforms,
    )


def _bind(binding: PluginBinding, *args: object) -> PluginBinding:
    factory = binding.factory
    snapshots = tuple((type(arg), arg.model_dump_json()) for arg in args)

    def build():
        return factory(*(model.model_validate_json(payload) for model, payload in snapshots))

    return replace(binding, factory=build)


def _materialize_huggingface_source(dataset) -> Path:
    payload = dataset.huggingface.model_dump(mode="json", exclude_none=True)
    content = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:24]
    directory = Path(dataset.work_dir) / "sources"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"huggingface-{digest}.json"
    if destination.exists():
        if destination.read_text(encoding="utf-8") != content:
            raise ValueError(f"HuggingFace source descriptor hash collision: {destination}")
        return destination
    temporary = directory / f".{destination.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
