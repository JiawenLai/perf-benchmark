"""Application-level assembly for the new Slot-shaped dataset configuration."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from perf_benchmark.application.assembly import PluginCatalog, Slot
from perf_benchmark.application.controllers import CONTROLLERS
from perf_benchmark.config.models import (
    DatasetConfig,
    DatasetReaderPluginConfig,
    FixedOutputTokensTransformPluginConfig,
    RecordAdapterPluginConfig,
    WorkloadBuilderPluginConfig,
)
from perf_benchmark.datasets.pipeline.composition import (
    ResolvedDatasetPlan,
    _bind,
    _materialize_huggingface_source,
    resolve_dataset_format,
)
from perf_benchmark.datasets.pipeline.policies import FixedOutputTokenTransform
from perf_benchmark.datasets.plugins import (
    ADAPTERS,
    BUILDERS,
    READERS,
    TRANSFORMS,
    load_builtin_dataset_plugins,
)


def resolve_dataset_assembly_source(dataset: DatasetConfig) -> Path:
    if dataset.huggingface is not None:
        return _materialize_huggingface_source(dataset)
    assert dataset.path is not None
    return dataset.path


def _tokenizer_manifest(tokenizer) -> dict[str, object] | None:
    return None if tokenizer is None else tokenizer.model_dump(mode="json")


def resolve_dataset_assembly_plan(dataset, workload) -> ResolvedDatasetPlan:
    """Resolve dataset Plugin config into one frozen executable plan."""

    load_builtin_dataset_plugins()
    controller = CONTROLLERS.resolve(workload.kind)
    unit_kind = getattr(controller.factory, "unit_kind", None)
    if unit_kind not in {"independent", "conversation"}:
        raise ValueError(
            f"workload controller {controller.name!r} has invalid unit_kind capability "
            f"{unit_kind!r}"
        )
    reader_config = {} if dataset.reader is None else dataset.reader.model_dump(mode="json")
    if not reader_config:
        reader_config["kind"] = (
            "production-trace"
            if dataset.adapter.kind == "production-trace"
            else
            "huggingface"
            if dataset.huggingface is not None
            else resolve_dataset_format(dataset.path, "auto")
        )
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
                "adapter": dataset.adapter.model_dump(mode="json"),
                "transforms": [item.model_dump(mode="json") for item in dataset.transforms],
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
            {name: DatasetReaderPluginConfig for name in READERS.names()},
            minimum=1,
            maximum=1,
        )
    )
    catalog.register(
        Slot(
            "record-adapter",
            ("dataset", "adapter"),
            ADAPTERS,
            {name: RecordAdapterPluginConfig for name in ADAPTERS.names()},
            minimum=1,
            maximum=1,
        )
    )
    catalog.register(
        Slot(
            "dataset-transform",
            ("dataset", "transforms"),
            TRANSFORMS,
            {"fixed-output-tokens": FixedOutputTokensTransformPluginConfig},
            minimum=0,
            maximum=None,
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
    if plan.reader.name == "synthetic-token":
        reader_config["tokenizer"] = _tokenizer_manifest(dataset.tokenizer)
    if plan.reader.name == "huggingface" and dataset.huggingface is not None:
        reader_config["source"] = dataset.huggingface.model_dump(mode="json", exclude_none=True)
    if plan.reader.name == "production-trace":
        reader_config["max_record_bytes"] = dataset.trace_max_record_bytes
    reader = _bind(replace(plan.reader, config=reader_config), dataset)

    adapter_spec = ADAPTERS.resolve(plan.adapter.name)
    supported_units = frozenset(adapter_spec.capabilities.get("unit_kinds", ()))
    if unit_kind not in supported_units:
        raise ValueError(
            f"dataset adapter {plan.adapter.name!r} supports {sorted(supported_units)!r}, "
            f"but workload {workload.kind!r} requires {unit_kind!r} units"
        )
    if dataset.tokenizer is not None and not (
        adapter_spec.capabilities.get("tokenizer") or plan.reader.name == "synthetic-token"
    ):
        raise ValueError(f"dataset adapter {plan.adapter.name!r} does not accept dataset.tokenizer")
    if dataset.shared_prefix and not adapter_spec.capabilities.get("shared_prefix"):
        raise ValueError(
            f"dataset adapter {plan.adapter.name!r} does not support shared_prefix"
        )
    required_context = adapter_spec.capabilities.get("required_context")
    selected_context = getattr(getattr(workload, "context", None), "kind", None)
    if required_context is not None and selected_context != required_context:
        raise ValueError(
            f"dataset adapter {plan.adapter.name!r} requires workload context {required_context!r}"
        )
    adapter_config: dict[str, object] = {}
    if adapter_spec.capabilities.get("tokenizer"):
        adapter_config["tokenizer"] = _tokenizer_manifest(dataset.tokenizer)
    if adapter_spec.capabilities.get("shared_prefix"):
        adapter_config["shared_prefix"] = dataset.shared_prefix
    if "conversation" in supported_units:
        adapter_config["context_kind"] = selected_context
    if plan.adapter.name == "production-trace":
        adapter_config.update(
            body_allowlist=dataset.trace_body_allowlist,
            header_allowlist=tuple(item.lower() for item in dataset.trace_header_allowlist),
            max_record_bytes=dataset.trace_max_record_bytes,
            redaction_policy="trace-envelope-v1",
            hmac_key_fingerprint=hashlib.sha256(
                dataset.trace_hmac_key.get_secret_value().encode()
            ).hexdigest(),
        )
    adapter = _bind(replace(plan.adapter, config=adapter_config), dataset, workload)

    transforms = tuple(
        replace(
            binding,
            factory=lambda output_tokens=binding.config["output_tokens"]: (
                FixedOutputTokenTransform(output_tokens)
            ),
        )
        for binding in plan.transforms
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
    return ResolvedDatasetPlan(reader, adapter, transforms, builder)
