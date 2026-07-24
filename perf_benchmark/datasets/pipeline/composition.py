from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.datasets.plugins import (
    ADAPTERS,
    BUILDERS,
    READERS,
    TRANSFORMS,
    load_builtin_dataset_plugins,
)


_SUFFIX_FORMATS = {
    ".json": "json",
    ".jsonl": "jsonl",
    ".csv": "csv",
    ".xlsx": "xlsx",
    ".parquet": "parquet",
    ".arrow": "arrow",
}
_SESSION_WORKLOADS = {"fixed-active-sessions", "session-request-rate"}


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


def resolve_dataset_config(dataset):
    updates = {}
    if dataset.format == "huggingface" and dataset.huggingface is not None:
        updates["path"] = _materialize_huggingface_source(dataset)
    resolved = resolve_dataset_format(updates.get("path", dataset.path), dataset.format)
    if resolved != dataset.format:
        updates["format"] = resolved
    return dataset if not updates else dataset.model_copy(update=updates)


def resolve_dataset_plan(dataset, workload) -> ResolvedDatasetPlan:
    load_builtin_dataset_plugins()
    resolved_format = resolve_dataset_format(dataset.path, dataset.format)
    unit_kind = "conversation" if workload.kind in _SESSION_WORKLOADS else "independent"
    reader = READERS.binding(resolved_format, config={"format": resolved_format}, order=0)
    adapter_spec = ADAPTERS.resolve(dataset.adapter)
    supported_units = frozenset(adapter_spec.capabilities.get("unit_kinds", ()))
    if unit_kind not in supported_units:
        raise ValueError(
            f"dataset adapter {dataset.adapter!r} supports {sorted(supported_units)!r}, "
            f"but workload {workload.kind!r} requires {unit_kind!r} units"
        )
    if dataset.tokenizer is not None and not (
        adapter_spec.capabilities.get("tokenizer") or resolved_format == "synthetic-token"
    ):
        raise ValueError(f"dataset adapter {adapter_spec.name!r} does not accept dataset.tokenizer")
    if dataset.shared_prefix and not adapter_spec.capabilities.get("shared_prefix"):
        raise ValueError(
            f"dataset adapter {adapter_spec.name!r} does not support shared_prefix"
        )
    required_context = adapter_spec.capabilities.get("required_context")
    selected_context = getattr(getattr(workload, "context", None), "kind", None)
    if required_context is not None and selected_context != required_context:
        raise ValueError(
            f"dataset adapter {adapter_spec.name!r} requires workload context {required_context!r}"
        )
    adapter = adapter_spec.binding(config={"adapter": dataset.adapter}, order=1)
    transforms = (
        (
            TRANSFORMS.binding(
                "fixed-output-tokens",
                config={"output_tokens": dataset.fixed_output_tokens},
                order=2,
            ),
        )
        if dataset.fixed_output_tokens is not None
        else ()
    )
    builder_name = "conversation-trace" if unit_kind == "conversation" else "independent-request"
    builder = BUILDERS.binding(
        builder_name,
        config={"unit_kind": unit_kind},
        order=2 + len(transforms),
    )
    return ResolvedDatasetPlan(reader, adapter, transforms, builder)


def build_dataset_components(
    dataset, workload, plan: ResolvedDatasetPlan | None = None
) -> DatasetComponents:
    plan = plan or resolve_dataset_plan(dataset, workload)
    reader = plan.reader.factory(dataset)
    adapter = plan.adapter.factory(dataset, workload)
    if adapter.wrap_reader is not None:
        reader = adapter.wrap_reader(reader)
    transforms = tuple(binding.factory(dataset) for binding in plan.transforms)
    builder = plan.builder.factory(dataset)
    return DatasetComponents(
        reader,
        adapter.normalizer,
        builder,
        plan.bindings,
        transforms,
    )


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
