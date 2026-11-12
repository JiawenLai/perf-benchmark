import pytest

from perf_benchmark.core.models import Run, require_metadata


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


@pytest.mark.parametrize("terminal", ["failed", "cancelled"])
def test_post_load_terminal_change_preserves_execution_end_clocks(monkeypatch, terminal):
    from perf_benchmark.core import models

    monkeypatch.setattr(models, "now", lambda: "2026-11-11T00:00:00+00:00")
    monkeypatch.setattr(models, "perf_counter_ns", lambda: 10)
    run = Run(name="ended")
    run.prepare()
    run.start()
    monkeypatch.setattr(models, "perf_counter_ns", lambda: 100)
    run.finish()
    assert (run.finished_at, run.measurements.lifecycle.completed_ns) == ("2026-11-11T00:00:00+00:00", 100)
    monkeypatch.setattr(models, "now", lambda: "2026-11-11T00:01:00+00:00")
    monkeypatch.setattr(models, "perf_counter_ns", lambda: 200)
    if terminal == "failed":
        run.fail("quality cleanup failed")
    else:
        run.finish("quality drain cancelled")
    assert run.status == terminal
    assert (run.finished_at, run.measurements.lifecycle.completed_ns) == ("2026-11-11T00:00:00+00:00", 100)


def test_require_metadata_copies_nested_json_values() -> None:
    source = {"nested": {"items": [True, 1, 1.5, "text", None]}}

    metadata = require_metadata(source, event="run.before_start")

    assert metadata == source
    assert metadata is not source
    assert metadata["nested"] is not source["nested"]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({b"key": "value"}, "keys must be strings"),
        ({"payload": b"body"}, "values must be JSON-compatible"),
        ({"nested": [{"payload": b"body"}]}, "values must be JSON-compatible"),
    ],
)
def test_require_metadata_rejects_non_json_values(value, message) -> None:
    with pytest.raises(TypeError, match=message):
        require_metadata(value, event="trial.before_start")


@pytest.mark.parametrize("kind", ["Trial", "Session", "Turn"])
def test_execution_entities_require_explicit_identity(kind):
    from perf_benchmark.core import models
    from perf_benchmark.pipeline.preparation.payloads import PayloadRef

    arguments = {"Trial": {}, "Session": {"turns": []},
                 "Turn": {"request_payload_ref": PayloadRef(0, 0)}}[kind]
    with pytest.raises(TypeError, match="id"):
        getattr(models, kind)(**arguments)
    assert getattr(models, kind)(id="explicit", **arguments).id == "explicit"
