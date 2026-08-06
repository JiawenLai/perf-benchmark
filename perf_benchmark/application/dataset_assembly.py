# Application-level assembly for the new Slot-shaped dataset configuration.

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from perf_benchmark.application.assembly import PluginCatalog, Slot
from perf_benchmark.application.controllers import CONTROLLERS
from perf_benchmark.core.resource_locator import locate_resource
from perf_benchmark.config.models import (
    DatasetConfig,
    RecordNormalizerPluginConfig,
    StrictModel,
    WorkloadBuilderPluginConfig,
)
from perf_benchmark.datasets.pipeline.composition import (
    ResolvedDatasetPlan,
    _bind,
    _materialize_hub_dataset_source,
    _materialize_generation_source,
    resolve_dataset_format,
)
from perf_benchmark.datasets.plugins import (
    BUILDERS,
    NORMALIZERS,
    READERS,
    load_builtin_dataset_plugins,
)


class _InferredReaderConfig(StrictModel):
    kind: str


def resolve_dataset_assembly_source(dataset: DatasetConfig) -> Path:
    if dataset.generation is not None:
        return _materialize_generation_source(dataset)
    assert dataset.path is not None
    located = locate_resource(dataset.path, resource_kind="dataset")
    if located.kind == "local":
        assert located.path is not None
        return located.path
    assert located.resource_id is not None
    return _materialize_hub_dataset_source(dataset, located.resource_id)


def _tokenizer_manifest(tokenizer) -> dict[str, object] | None:
    return None if tokenizer is None else tokenizer.model_dump(mode="json")


def resolve_dataset_assembly_plan(dataset, workload) -> ResolvedDatasetPlan:
    # Resolve dataset Plugin config into one frozen executable plan.

    load_builtin_dataset_plugins()
    controller = CONTROLLERS.resolve(workload.kind)
    unit_kind = getattr(controller.factory, "unit_kind", None)
    if unit_kind not in {"independent", "conversation"}:
        raise ValueError(
            f"workload controller {controller.name!r} has invalid unit_kind capability "
            f"{unit_kind!r}"
        )
    located = (
        None
        if dataset.generation is not None
        else locate_resource(
            dataset.path,
            resource_kind="dataset",
            require_local_exists=False,
        )
    )
    reader_config = {
        "kind": (
            "synthetic-token"
            if dataset.generation is not None
            else "production-trace"
            if dataset.normalizer.kind == "production-trace"
            else
            "huggingface"
            if located.kind == "hub"
            else (
                "directory"
                if located.path.is_dir()
                else resolve_dataset_format(located.path, dataset.format or "auto")
            )
        )
    }
    builder_config = {} if dataset.builder is None else dataset.builder.model_dump(mode="json")
    if not builder_config:
        builder_config["kind"] = (
            "conversation-trace" if unit_kind == "conversation" else "independent-request"
        )

    catalog = _dataset_plugin_catalog()
    graph = catalog.resolve(
        {
            "dataset": {
                "reader": reader_config,
                "normalizer": dataset.normalizer.model_dump(mode="json"),
                "builder": builder_config,
            }
        }
    )
    plan = ResolvedDatasetPlan.from_bindings(graph.bindings)
    return _materialize_dataset_plan(plan, dataset, workload, unit_kind)


def _dataset_plugin_catalog() -> PluginCatalog:
    catalog = PluginCatalog()
    catalog.register(
        Slot(
            "dataset-reader",
            ("dataset", "reader"),
            READERS,
            {name: _InferredReaderConfig for name in READERS.names()},
            minimum=1,
            maximum=1,
        )
    )
    catalog.register(
        Slot(
            "record-normalizer",
            ("dataset", "normalizer"),
            NORMALIZERS,
            {name: RecordNormalizerPluginConfig for name in NORMALIZERS.names()},
            minimum=1,
            maximum=1,
        )
    )
    catalog.register(
        Slot(
            "workload-builder",
            ("dataset", "builder"),
            BUILDERS,
            {name: WorkloadBuilderPluginConfig for name in BUILDERS.names()},
            minimum=1,
            maximum=1,
        )
    )
    catalog.freeze()
    return catalog


def _materialize_dataset_plan(
    plan: ResolvedDatasetPlan, dataset, workload, unit_kind: str
) -> ResolvedDatasetPlan:
    reader_config: dict[str, object] = {}
    if plan.reader.name in {"directory", "parquet", "arrow"}:
        reader_config["batch_rows"] = dataset.ingest_batch_rows
    if plan.reader.name == "directory":
        reader_config["selected_format"] = dataset.format
        reader_config["memory_budget_mb"] = dataset.memory_budget_mb
    if plan.reader.name == "synthetic-token":
        reader_config["tokenizer"] = _tokenizer_manifest(dataset.tokenizer)
    if plan.reader.name == "production-trace":
        reader_config["max_record_bytes"] = dataset.trace_max_record_bytes
    reader = _bind(replace(plan.reader, config=reader_config), dataset)

    normalizer_spec = NORMALIZERS.resolve(plan.normalizer.name)
    supported_units = frozenset(normalizer_spec.capabilities.get("unit_kinds", ()))
    if unit_kind not in supported_units:
        raise ValueError(
            f"dataset normalizer {plan.normalizer.name!r} supports {sorted(supported_units)!r}, "
            f"but workload {workload.kind!r} requires {unit_kind!r} units"
        )
    if dataset.tokenizer is not None and not (
        normalizer_spec.capabilities.get("tokenizer") or plan.reader.name == "synthetic-token"
    ):
        raise ValueError(
            f"dataset normalizer {plan.normalizer.name!r} does not accept dataset.tokenizer"
        )
    if dataset.shared_prefix and not normalizer_spec.capabilities.get("shared_prefix"):
        raise ValueError(
            f"dataset normalizer {plan.normalizer.name!r} does not support shared_prefix"
        )
    required_context = normalizer_spec.capabilities.get("required_context")
    selected_context = getattr(getattr(workload, "context", None), "kind", None)
    if required_context is not None and selected_context != required_context:
        raise ValueError(
            f"dataset normalizer {plan.normalizer.name!r} requires workload context {required_context!r}"
        )
    normalizer_config: dict[str, object] = {}
    if normalizer_spec.capabilities.get("tokenizer"):
        normalizer_config["tokenizer"] = _tokenizer_manifest(dataset.tokenizer)
    if normalizer_spec.capabilities.get("shared_prefix"):
        normalizer_config["shared_prefix"] = dataset.shared_prefix
    if "conversation" in supported_units:
        normalizer_config["context_kind"] = selected_context
    if plan.normalizer.name == "production-trace":
        normalizer_config.update(
            body_allowlist=dataset.trace_body_allowlist,
            header_allowlist=tuple(item.lower() for item in dataset.trace_header_allowlist),
            max_record_bytes=dataset.trace_max_record_bytes,
            redaction_policy="trace-envelope-v1",
            hmac_key_fingerprint=hashlib.sha256(
                dataset.trace_hmac_key.encode()
            ).hexdigest(),
        )
    normalizer = _bind(
        replace(plan.normalizer, config=normalizer_config), dataset, workload
    )

    builder_config: dict[str, object] = {"unit_kind": unit_kind}
    if unit_kind == "conversation":
        builder_config.update(
            allow_user_key_fallback=dataset.allow_user_key_fallback,
            idle_gap_seconds=dataset.idle_gap_seconds,
        )
    else:
        builder_config.update(
            batch_rows=dataset.ingest_batch_rows,
            batch_bytes=dataset.ingest_batch_bytes,
        )
    builder_spec = BUILDERS.resolve(plan.builder.name)
    if builder_spec.capabilities.get("unit_kind") != unit_kind:
        raise ValueError(
            f"dataset builder {plan.builder.name!r} produces "
            f"{builder_spec.capabilities.get('unit_kind')!r}, but workload {workload.kind!r} "
            f"requires {unit_kind!r} units"
        )
    builder = _bind(replace(plan.builder, config=builder_config), dataset)
    return ResolvedDatasetPlan(reader, normalizer, builder)
