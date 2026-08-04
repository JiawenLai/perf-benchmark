"""Scope-owned Prepared Dataset acquisition and lifetime."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

from perf_benchmark.application.components import freeze_plugin_registries
from perf_benchmark.application.dataset_assembly import (
    resolve_dataset_assembly_plan,
    resolve_dataset_assembly_source,
)
from perf_benchmark.core.errors import LifecycleCleanupError
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.composition import build_dataset_components

_ACTIVE_EXCEPTION = object()


def _prepare_dataset(
    dataset,
    workload,
    *,
    cache_policy: str | None = None,
    component_graph=None,
):
    plan = (
        resolve_dataset_assembly_plan(dataset, workload)
        if component_graph is None
        else component_graph.dataset_plan()
    )
    source = resolve_dataset_assembly_source(dataset)
    components = build_dataset_components(plan)
    freeze_plugin_registries()
    pipeline = DatasetPipeline(
        components.reader,
        components.normalizer,
        components.builder,
        components.transforms,
        plugin_bindings=components.bindings,
    )
    config = DatasetPrepareConfig(
        work_dir=dataset.work_dir,
        memory_budget_mb=dataset.memory_budget_mb,
        ingest_batch_rows=dataset.ingest_batch_rows,
        ingest_batch_bytes=dataset.ingest_batch_bytes,
        cache_policy=cache_policy or dataset.cache_policy,
        cache_ttl_hours=dataset.cache_ttl_hours,
        max_work_db_bytes=dataset.max_work_db_bytes,
    )
    return pipeline, config, pipeline.prepare(source, config)


class PreparedDatasetScope:
    def __init__(self, prepared: Any, cleanup: Callable[[], None]) -> None:
        self.prepared = prepared
        self._cleanup = cleanup
        self.released = False
        self.cleanup_error: LifecycleCleanupError | None = None

    @classmethod
    def acquire(
        cls,
        dataset,
        workload,
        *,
        cache_policy: str | None = None,
        component_graph=None,
    ) -> PreparedDatasetScope:
        pipeline, config, prepared = _prepare_dataset(
            dataset,
            workload,
            cache_policy=cache_policy,
            component_graph=component_graph,
        )
        return cls(prepared, lambda: pipeline.release(prepared, config))

    def __enter__(self):
        return self.prepared

    def __exit__(self, typ, value, traceback) -> bool:
        self.release(value)
        return False

    def release(self, primary_error: object = _ACTIVE_EXCEPTION) -> None:
        if self.released:
            return
        if primary_error is _ACTIVE_EXCEPTION:
            primary_error = sys.exception()
        self.released = True
        try:
            self._cleanup()
        except Exception as error:
            cleanup_error = LifecycleCleanupError(
                "prepared dataset cleanup failed", cause=error
            )
            self.cleanup_error = cleanup_error
            if isinstance(primary_error, BaseException):
                primary_error.add_note(
                    f"prepared dataset cleanup failed: {type(error).__name__}"
                )
            else:
                raise cleanup_error from error
