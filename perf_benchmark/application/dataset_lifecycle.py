# Scope-owned Prepared Dataset acquisition and lifetime.

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from perf_benchmark.application.dataset_preparation import prepare_application_dataset
from perf_benchmark.core.errors import LifecycleCleanupError
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer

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
        effective_policy = cache_policy or getattr(dataset, "cache_policy", "reuse")
        if hasattr(effective_policy, "value"):
            effective_policy = effective_policy.value
        prepared = prepare_application_dataset(
            dataset,
            workload,
            cache_policy=effective_policy,
        )
        return cls(
            prepared,
            lambda: DatasetPreparer.release(
                _prepared_reference(prepared), cache_policy=effective_policy
            ),
        )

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


def _prepared_reference(prepared):
    """Return the route-store reference carried by the application compatibility view."""
    reference = getattr(prepared, "reference", None)
    if reference is not None:
        return reference
    # The current application view predates PreparedDatasetRef.  Keep cleanup
    # scoped to its concrete store directory and never infer a cache key here.
    from perf_benchmark.datasets.preparation import PreparedDatasetRef

    return PreparedDatasetRef(Path(prepared.store_uri).parent)
