# Scope-owned Prepared Dataset acquisition and lifetime.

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

class PreparedDatasetScope:
    def __init__(self, prepared: Any, cleanup: Callable[[], None]) -> None:
        self.prepared, self._cleanup = prepared, cleanup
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
            media_max_item_bytes=dataset.media_max_item_bytes,
            media_max_aggregate_bytes=dataset.media_max_aggregate_bytes,
            media_max_items=dataset.media_max_items,
            media_max_items_per_request=dataset.media_max_items_per_request,
            protocol_media=(
                None
                if component_graph is None
                else component_graph.plugin("protocol-client").capabilities.get("media")
            ),
        )
        prepared = pipeline.prepare(source, config)
        return cls(prepared, lambda: pipeline.release(prepared, config))

    def __enter__(self):
        return self.prepared

    def __exit__(self, typ, value, traceback) -> bool:
        self.release(value)
        return False

    def release(self, primary_error: BaseException | None = None) -> None:
        if self.released:
            return
        primary_error = primary_error or sys.exc_info()[1]
        self.released = True
        try:
            self._cleanup()
        except Exception as error:
            self.cleanup_error = LifecycleCleanupError(
                "prepared dataset cleanup failed", cause=error
            )
            if isinstance(primary_error, BaseException):
                message = f"prepared dataset cleanup failed: {type(error).__name__}"
                if add_note := getattr(primary_error, "add_note", None):
                    add_note(message)
                else:
                    primary_error.__context__ = self.cleanup_error
                return
            raise self.cleanup_error from error
