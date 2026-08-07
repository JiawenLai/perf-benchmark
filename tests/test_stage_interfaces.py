from __future__ import annotations

import inspect

from perf_benchmark.application.load_executor import LoadExecutor
from perf_benchmark.application.workload_preparer import WorkloadPreparer


def test_workload_preparer_and_load_executor_are_async_stage_boundaries():
    assert inspect.iscoroutinefunction(WorkloadPreparer.prepare)
    assert inspect.iscoroutinefunction(LoadExecutor.execute)
