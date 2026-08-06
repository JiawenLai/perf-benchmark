from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.core.resource_locator import HUB_PROVIDER_CHAIN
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


@dataclass(frozen=True, slots=True)
class ResolvedDatasetPlan:
    reader: PluginBinding
    normalizer: PluginBinding
    builder: PluginBinding

    @property
    def bindings(self) -> tuple[PluginBinding, ...]:
        return (self.reader, self.normalizer, self.builder)

    @classmethod
    def from_bindings(cls, bindings) -> ResolvedDatasetPlan:
        grouped = {
            category: tuple(item for item in bindings if item.category == category)
            for category in (
                "dataset-reader",
                "record-normalizer",
                "workload-builder",
            )
        }
        try:
            (reader,) = grouped["dataset-reader"]
            (normalizer,) = grouped["record-normalizer"]
            (builder,) = grouped["workload-builder"]
        except ValueError as error:
            raise ValueError(
                "resolved dataset plan requires exactly one reader, normalizer, and builder"
            ) from error
        return cls(reader, normalizer, builder)


def resolve_dataset_format(path: str | Path | None, configured_format: str) -> str:
    if configured_format != "auto":
        return configured_format
    if path is None:
        raise ValueError("dataset.path is required when format='auto'")
    source = Path(path)
    if source.is_dir():
        return "directory"
    if source.is_file() or not source.exists():
        try:
            return _SUFFIX_FORMATS[source.suffix.lower()]
        except KeyError as error:
            supported = ", ".join(sorted(_SUFFIX_FORMATS))
            raise ValueError(
                f"cannot infer dataset format from {source}; supported suffixes: {supported}"
            ) from error
    raise ValueError(f"cannot infer dataset format from source: {source}")


def build_dataset_components(
    plan: ResolvedDatasetPlan,
) -> DatasetComponents:
    reader = plan.reader.factory()
    normalizer = plan.normalizer.factory()
    if normalizer.wrap_reader is not None:
        reader = normalizer.wrap_reader(reader)
    builder = plan.builder.factory()
    return DatasetComponents(
        reader,
        normalizer.normalizer,
        builder,
        plan.bindings,
    )


def _bind(binding: PluginBinding, *args: object) -> PluginBinding:
    factory = binding.factory
    snapshots = tuple((type(arg), arg.model_dump_json()) for arg in args)

    def build():
        return factory(*(model.model_validate_json(payload) for model, payload in snapshots))

    return replace(binding, factory=build)


def _materialize_hub_dataset_source(dataset, resource_id: str) -> Path:
    variants = {
        key: value
        for key, value in {
            "subset": dataset.subset,
            "split": dataset.split,
        }.items()
        if value is not None
    }
    return _materialize_source_descriptor(
        dataset,
        {
            "dataset": resource_id,
            "provider_chain": list(HUB_PROVIDER_CHAIN),
            "revision": "default",
            **variants,
        },
        "hub-dataset",
    )


def _materialize_generation_source(dataset) -> Path:
    generation = dataset.generation
    assert generation is not None
    payload = generation.model_dump(mode="json", exclude_none=True)
    kind = payload.pop("kind")
    if kind == "explicit-synthetic":
        payload["kind"] = "chat"
    else:
        assert dataset.path is not None
        source = Path(dataset.path).expanduser().resolve()
        if not source.exists():
            raise ValueError(
                f"{kind} generation currently requires an existing local dataset path: {source}"
            )
        if kind == "token-corpus":
            payload["kind"] = "chat"
            payload["corpus"] = {"path": str(source)}
        elif kind == "empirical":
            payload["kind"] = "empirical"
            payload["profile"] = {"path": str(source)}
        else:
            raise ValueError(f"unsupported generation kind: {kind}")
    return _materialize_source_descriptor(dataset, payload, "generation")


def _materialize_source_descriptor(dataset, payload, prefix: str) -> Path:
    content = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:24]
    directory = Path(dataset.work_dir) / "sources"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{prefix}-{digest}.json"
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
