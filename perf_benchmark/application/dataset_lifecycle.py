"""Scope-owned prepared dataset lifetime."""
from __future__ import annotations
import sys
from dataclasses import dataclass
from perf_benchmark.core.errors import LifecycleCleanupError
_ACTIVE_EXCEPTION = object()
@dataclass(slots=True)
class PreparedDatasetScope:
    pipeline: object
    prepared: object
    config: object
    released: bool = False
    def __enter__(self): return self.prepared
    def __exit__(self, typ, value, traceback):
        self.release(value)
        return False
    def release(self, primary_error=_ACTIVE_EXCEPTION):
        if self.released:
            return
        if primary_error is _ACTIVE_EXCEPTION:
            primary_error = sys.exception()
        self.released = True
        try:
            self.pipeline.release(self.prepared, self.config)
        except Exception as error:
            if primary_error is not None:
                primary_error.add_note(f"prepared dataset cleanup failed: {error}")
            else:
                raise LifecycleCleanupError("prepared dataset cleanup failed", cause=error) from error
