import pytest

from perf_benchmark.core.models import Run


def test_run_preparation_is_separate_from_execution() -> None:
    run = Run(name="lifecycle")
    run.prepare()
    assert run.status == "preparing"
    assert run.preparing_at is not None
    assert run.started_at is None
    assert run.measurements.preparation.started_ns is not None

    run.start()
    assert run.status == "running"
    assert run.started_at is not None
    assert run.measurements.preparation.completed_ns is not None
    assert run.measurements.lifecycle.started_ns is not None


def test_run_cannot_start_before_preparation() -> None:
    with pytest.raises(RuntimeError, match="preparing"):
        Run(name="invalid").start()
