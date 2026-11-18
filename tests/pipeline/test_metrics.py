from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord

from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from typing import cast
import asyncio
from dataclasses import FrozenInstanceError, replace
from threading import Event, get_ident

import pytest

from perf_benchmark.core.models import (
    LifecycleMeasurements,
    RequestMeasurements,
    Run,
    Session,
    SessionMeasurements,
    Trial,
    Turn,
    TurnMeasurements,
)
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile,
    RepetitionPlan,
    ResourceLimits,
    TrialFact,
    TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.metrics import MetricUpdate, TrialMetricReport, MetricsCapabilities
from perf_benchmark.pipeline.results.measurement import (
    AttemptFact,
    OccupancyFact,
    ResponseTrace,
    SessionFact,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.contracts.executor import AttemptPlan, AttemptResult


class Backend:
    def __init__(self):
        self.calls = []
        self.facts = []

    def called(self, method):
        self.calls.append((method, get_ident()))

    def compare(self, baseline, candidate, specification):
        raise NotImplementedError("test backend does not implement comparison")

    def describe(self):
        return MetricsCapabilities((), ())

    def create_backend(self, *, seed: int):
        return self

    def open(self):
        self.called("open")

    def consume(self, facts):
        self.called("consume")
        self.facts.extend(facts)
        return [
            MetricUpdate(
                "attempt"
                if isinstance(f, AttemptFact)
                else "session"
                if isinstance(f, SessionFact)
                else "turn",
                f.id,
                {"custom": ScalarMetricRecord("count", "available", None, "test", {"value": 7})},
                f.attempts if isinstance(f, AttemptFact) else 0,
            )
            for f in facts
            if not isinstance(f, OccupancyFact)
        ]

    def finalize_trial(self, fact):
        self.called("finalize_trial")
        self.trial_fact = fact
        return TrialMetricReport((), (), {"custom_count": 3}, {"custom_diagnostic": True})

    def release_trial(self, trial_id):
        self.called("release_trial")

    def finalize_run(self, run_id):
        self.called("finalize_run")
        return ()

    def close(self):
        self.called("close")


def turn():
    return Turn(
        id="turn",
        session_id="session",
        request_payload_ref=PayloadRef(0, 0),
        status="succeeded",
        metadata={"nested": {"values": [1, 2]}},
        usage={"completion_tokens": 3},
        measurements=TurnMeasurements(
            LifecycleMeasurements(1, 6),
            RequestMeasurements(
                attempts=2,
                started_ns=2,
                response_completed_ns=5,
                response_mode="stream",
            ),
            0,
        ),
    )


def trial_fact(trial: Trial) -> TrialFact:
    return TrialFact(
        trial_id=trial.id,
        status=trial.status,
        load_profile=LoadProfile(
            "test", target_concurrency=1, max_active_sessions=1, max_concurrency=1
        ),
        resource_limits=ResourceLimits(1, 1, 1),
        comparison=None,
        repetition=RepetitionPlan(),
        scheduling=TrialSchedulingFact(),
    )


@pytest.mark.parametrize("counts", [
    {"completion_tokens": "private"}, {"completion_tokens": "invalid"}, {"other": 1}, {"prompt_tokens": -1},
])
def test_retokenized_snapshot_accepts_only_nonnegative_token_counts(counts):
    with pytest.raises(ValueError):
        ResponseTrace("turn", (), response_frame_retokenized=counts)


async def test_plugin_computes_only_metrics_and_runtime_preserves_isolated_facts(stage_context):
    backend, batches = Backend(), []
    main_thread = get_ident()

    def publish(batch):
        assert get_ident() != main_thread
        batches.append(batch)

    original = turn()
    last_usage = {"prompt_tokens": 4, "completion_tokens": None}
    token_counts = {"completion_tokens": 3}
    trace = ResponseTrace(original.id, ((3, 1, 1), (4, 1, 1)), 2,
                          response_frame_ns=(2, 3, 4, 5), response_frame_usage=last_usage,
                          response_frame_retokenized=token_counts)
    last_usage["prompt_tokens"] = 999
    token_counts["completion_tokens"] = 999
    result = AttemptResult(
        original.id,
        1,
        status="failed",
        error="transport failure",
        request=RequestMeasurements(attempts=1, started_ns=10, response_completed_ns=20),
        trace=ResponseTrace(original.id, (), 1, response_frame_ns=(12,),
                            response_frame_usage={"completion_tokens": "invalid"}),
        usage={"completion_tokens": 1},
        scenario_passed=True,
        plan=AttemptPlan(),
    )
    runtime = await MetricsRuntime.create(
        backend, stage_context("metrics"), publish_results=publish, wait_for_results=lambda: asyncio.sleep(0)
    )
    trial = Trial(id="trial", status="succeeded")
    collector = await runtime.open_trial(trial)
    collector.record_attempt(original, result)
    collector.record_turn(original, trace)
    collector.record_session(
        Session(
            id="session",
            trial_id="trial",
            turns=[original],
            status="succeeded",
            measurements=SessionMeasurements(LifecycleMeasurements(1, 7)),
        )
    )
    collector.record_occupancy("in_flight", 2, 1)
    nested = original.metadata["nested"]
    assert isinstance(nested, dict) and isinstance(nested["values"], list)
    nested["values"].append(99)
    original.measurements.request.started_ns = 99
    original.usage["completion_tokens"] = 99
    result.request.started_ns = 999
    result.usage["completion_tokens"] = 999
    try:
        fact = trial_fact(trial)
        await collector.finalize(trial, fact)
        assert backend.trial_fact is fact
        assert len(batches) == 1  # finalize waits for publication, not just backend consumption.
        batch = batches[0]
        assert batch.turns[0].metadata == {"nested": {"values": (1, 2)}}
        with pytest.raises(TypeError):
            batch.turns[0].metadata["nested"]["values"] = ()
        assert batch.turns[0].measurements["request"]["started_ns"] == 2
        assert batch.turns[0].usage == {"completion_tokens": 3}
        attempt = batch.attempts[0]
        assert (attempt.attempt, attempt.status, attempt.error, attempt.scenario_passed) == (
            1,
            "failed",
            "transport failure",
            True,
        )
        assert attempt.measurements["started_ns"] == 10
        assert attempt.usage == {"completion_tokens": 1}
        assert set(batch.turns[0].metrics) == {"custom"}
        assert len(batch.sessions) == 1
        fact = backend.facts[1]
        assert fact.response_samples is trace.samples
        assert fact.response_frame_ns == (2, 3, 4, 5)
        assert fact.response_frame_usage == {"prompt_tokens": 4, "completion_tokens": None}
        assert fact.response_frame_retokenized == {"completion_tokens": 3}
        with pytest.raises(TypeError):
            fact.response_frame_usage["prompt_tokens"] = 6
        with pytest.raises(TypeError):
            fact.response_frame_retokenized["completion_tokens"] = 4
        assert backend.facts[0].response_frame_ns == (12,)
        assert backend.facts[0].response_frame_usage == {"completion_tokens": "invalid"}
        with pytest.raises(FrozenInstanceError):
            fact.status = "failed"
        with pytest.raises(TypeError):
            fact.metadata["nested"]["values"][0] = 9
        with pytest.raises(TypeError):
            fact.usage["completion_tokens"] = 9
        assert trial.measurements.metric_counts == {"custom_count": 3}
        assert trial.measurements.diagnostics == {"custom_diagnostic": True}
    finally:
        await collector.close()
        await collector.close()
        await runtime.finalize(Run(id="run", name="run"))
        await runtime.close()
        await runtime.close()
    assert [name for name, _ in backend.calls] == [
        "open",
        "consume",
        "finalize_trial",
        "release_trial",
        "finalize_run",
        "close",
    ]
    assert len({thread for _, thread in backend.calls}) == 1
    assert backend.calls[0][1] != main_thread


@pytest.mark.parametrize(
    "fault", ["missing", "duplicate", "unknown", "wrong_attempt", "bad_metrics"]
)
async def test_invalid_metric_identities_fail_without_publication(stage_context, fault):
    backend = Backend()
    normal = backend.consume

    def consume(facts):
        updates = normal(facts)
        return {
            "missing": [],
            "duplicate": updates * 2,
            "unknown": [replace(updates[0], id="unknown")],
            "wrong_attempt": [replace(updates[0], attempt=3)],
            "bad_metrics": [replace(updates[0], metrics=cast(dict[str, ScalarMetricRecord], None))],
        }[fault]

    backend.consume = consume

    def publish(batch):
        pytest.fail("invalid metric results cannot reach Saver")

    ctx = stage_context("metrics")
    runtime = await MetricsRuntime.create(backend, ctx, publish_results=publish, wait_for_results=lambda: asyncio.sleep(0))
    collector = await runtime.open_trial(Trial(id="trial"))
    collector.record_turn(turn())
    with pytest.raises((ValueError, TypeError)):
        await runtime.writer.flush()
    assert ctx.cancellation.is_cancelled()
    with pytest.raises((ValueError, TypeError)):
        await collector.close()
    assert runtime.active_trial is None
    with pytest.raises((ValueError, TypeError)):
        await runtime.close()
    assert [name for name, _ in backend.calls][-2:] == ["release_trial", "close"]


async def test_empty_metrics_preserve_records_and_publication_is_awaited(stage_context):
    backend = Backend()
    backend.consume = lambda facts: [MetricUpdate("turn", f.id, {}) for f in facts]
    entered, release = Event(), Event()

    def publish(batch):
        assert batch.turns[0].metrics == {}
        entered.set()
        release.wait()

    runtime = await MetricsRuntime.create(
        backend, stage_context("metrics"), publish_results=publish, wait_for_results=lambda: asyncio.sleep(0)
    )
    trial = Trial(id="trial", status="succeeded")
    collector = await runtime.open_trial(trial)
    collector.record_turn(turn())
    finalizing = asyncio.create_task(collector.finalize(trial, trial_fact(trial)))
    assert await asyncio.to_thread(entered.wait, 2)
    assert not finalizing.done()
    assert not any(name == "finalize_trial" for name, _ in backend.calls)
    release.set()
    await finalizing
    await collector.close()
    await runtime.close()


@pytest.mark.parametrize(
    "failure", ["open", "consume", "finalize_trial", "publish", "release_trial"]
)
async def test_failure_always_closes_backend_once(stage_context, failure):
    backend = Backend()

    def fail(*args):
        backend.called(failure)
        raise RuntimeError(failure)

    if failure != "publish":
        setattr(backend, failure, fail)

    def publish(batch):
        if failure == "publish":
            fail()

    if failure == "open":
        with pytest.raises(RuntimeError, match=failure):
            await MetricsRuntime.create(backend, stage_context("metrics"), publish_results=publish, wait_for_results=lambda: asyncio.sleep(0))
    else:
        runtime = await MetricsRuntime.create(
            backend, stage_context("metrics"), publish_results=publish, wait_for_results=lambda: asyncio.sleep(0)
        )
        trial = Trial(id="trial", status="succeeded")
        collector = await runtime.open_trial(trial)
        collector.record_turn(turn())
        for operation in (
            lambda: collector.finalize(trial, trial_fact(trial)),
            collector.close,
            runtime.close,
        ):
            try:
                await operation()
            except RuntimeError as exc:
                assert str(exc) == failure
        await collector.close()
        await runtime.close()
    assert [name for name, _ in backend.calls].count("close") == 1


async def test_admission_wait_includes_downstream_and_remains_cancellable(stage_context):
    entered, available = asyncio.Event(), asyncio.Event()
    downstream_error = None

    async def downstream():
        entered.set()
        await available.wait()
        if downstream_error is not None:
            raise downstream_error

    runtime = await MetricsRuntime.create(
        Backend(), stage_context("metrics"), publish_results=lambda _: None,
        wait_for_results=downstream,
    )
    try:
        collector = await runtime.open_trial(Trial(id="trial"))
        waiting = asyncio.create_task(collector.wait_for_headroom())
        await asyncio.wait_for(entered.wait(), 1)
        assert not waiting.done()  # Metrics is empty, but Saver has no headroom.
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        available.set()
        await collector.wait_for_headroom()
        downstream_error = RuntimeError("downstream writer failed")
        with pytest.raises(RuntimeError, match="downstream writer failed"):
            await collector.wait_for_headroom()
        await collector.close()
    finally:
        await runtime.close()


def test_published_record_owns_backend_metrics_and_reuses_frozen_fact():
    from benchmarks.result_pipeline import facts
    from perf_benchmark.pipeline.results.measurement import TurnFact
    from perf_benchmark.pipeline.results.metrics import _computed
    fact = next(item for item in facts(1) if type(item) is TurnFact)
    statistics = {"value": 200}
    value = ScalarMetricRecord("ms", "available", None, "test", statistics)
    backend_metrics = {"e2e": value}
    record = _computed(fact, backend_metrics)
    statistics["value"] = 999
    backend_metrics.clear()
    assert record.metrics["e2e"] is value
    with pytest.raises(FrozenInstanceError):
        value.unit = "s"
    assert record.metrics["e2e"].statistics["value"] == 200
    assert record.metrics["e2e"].unit == "ms"
    assert record.metadata is fact.metadata
    assert record.usage is fact.usage
    with pytest.raises(TypeError):
        record.measurements["request"]["started_ns"] = 999
    with pytest.raises(TypeError):
        record.metrics["e2e"].statistics["value"] = 999


@pytest.mark.parametrize("statistics", [{"value": []}, {"value": {}}, {1: 2}])
def test_publication_rejects_mutable_or_untyped_metric_statistics(statistics):
    from benchmarks.result_pipeline import facts
    from perf_benchmark.pipeline.results.measurement import TurnFact
    from perf_benchmark.pipeline.results.metrics import _computed
    fact = next(item for item in facts(1) if type(item) is TurnFact)
    with pytest.raises(TypeError, match="scalar statistics"):
        _computed(fact, {"e2e": ScalarMetricRecord("ms", "available", None, "test", statistics)})


@pytest.mark.parametrize('statistics', [
    {'value': float('nan')}, {'value': float('inf')}, {'Authorization': 1},
])
def test_scalar_record_rejects_unsafe_values_before_publication(statistics):
    from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord
    with pytest.raises(ValueError):
        ScalarMetricRecord('ms', 'available', None, 'test', statistics)


@pytest.mark.parametrize('field,value', [
    ('unit', None), ('availability', 1), ('source', []),
    ('unavailable_reason', 'x' * 4097), ('formula_version', 'x' * 4097),
])
def test_scalar_record_validates_all_descriptive_fields(field, value):
    from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord
    fields = dict(unit='ms', availability='available', unavailable_reason=None,
                  source='test', statistics={'value': 1})
    fields[field] = value
    with pytest.raises((TypeError, ValueError)):
        ScalarMetricRecord(**fields)
