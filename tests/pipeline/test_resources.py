from collections import Counter

import pyarrow as pa
import pytest

from perf_benchmark.runtime.attempt import AttemptResult
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.contracts.results import MetricUpdate, TrialMetricReport
from perf_benchmark.pipeline.measurement import AttemptFact, OccupancyFact, SessionFact
from perf_benchmark.pipeline.streaming import NORMALIZED_SCHEMA
from perf_benchmark.plugins.scheduler.single_turn_closed_loop import SingleTurnClosedLoopScheduler
from perf_benchmark.plugins.scheduler.single_turn_open_loop import SingleTurnOpenLoopScheduler
from perf_benchmark.plugins.selector.token_length import TokenLengthSelector
from perf_benchmark.runtime.cancellation import CancellationToken


def pipeline_resources(*, fail=None, cancel=None):
    closed = Counter()
    saved = []
    faults = {fail} if isinstance(fail, str) else set(fail or ())

    def close(name):
        closed[name] += 1
        if f"{name}.close" in faults:
            raise RuntimeError(f"{name}.close")

    class Source:
        async def close(self):
            close("source")

    class Loader:
        async def open(self, run, ctx):
            return Source()

    class Normalizer:
        async def transform(self, source, run, ctx):
            if "normalization" in faults:
                raise ValueError("normalization")
            ref = ctx.payloads.append(b"{}")
            yield pa.RecordBatch.from_pylist(
                [
                    {
                        "source_order": 0,
                        "session_id": "session",
                        "turn_id": "turn",
                        "turn_order_key": 0,
                        "input_kind": "chat",
                        "context_mode": "snapshot",
                        "request_payload_offset": ref.offset,
                        "request_payload_bytes": ref.byte_length,
                        "estimated_input_tokens": 1,
                        "reference_output_tokens": 1,
                        "metadata_json": "{}",
                    }
                ],
                schema=NORMALIZED_SCHEMA,
            )

    class Runtime:
        async def prepare(self, run, ctx):
            if "runtime.prepare" in faults:
                raise ValueError("runtime.prepare")
            if cancel:
                cancel.cancel("requested stop")

        async def prepare_attempt(self, *args):
            return object()

        async def execute_attempt(self, session, turn, prepared, ctx, attempt, signal):
            return AttemptResult(turn.id, attempt)

        async def release(self, prepared):
            pass

        async def close_session(self, session):
            pass

        async def close(self):
            close("runtime")

    class Executor:
        async def create_runtime(self, trial, ctx):
            return Runtime()

    class Metrics:
        def create_backend(self, settings):
            return self

        def open(self):
            pass

        def consume(self, facts):
            return [MetricUpdate(
                "attempt" if isinstance(f, AttemptFact) else "session" if isinstance(f, SessionFact) else "turn",
                f.id, {}, f.attempts if isinstance(f, AttemptFact) else 0,
            ) for f in facts if not isinstance(f, OccupancyFact)]

        def finalize_trial(self, *args):
            if "collector.finalize" in faults:
                raise ValueError("collector.finalize")
            return TrialMetricReport((), (), {}, {})

        def release_trial(self, trial_id):
            close("collector")

        def finalize_run(self, run_id):
            return ()

        def close(self):
            close("metrics")

    class Saver:
        written_trial_parameters = []

        async def open(self, run, ctx):
            return self

        async def write_trial(self, trial):
            self.written_trial_parameters.append(dict(trial.parameters))

        async def write_session(self, session):
            pass

        async def write_results(self, batch):
            pass

        async def write_metric_points(self, points):
            pass

        async def flush(self):
            pass

        async def finalize(self, run):
            saved.append(run.status)
            return object()

        async def close(self):
            close("saver")

    class Exporter:
        async def export(self, *args):
            if "exporter" in faults:
                raise ValueError("exporter")

    registry = StageRegistry()
    for stage, factory in zip(
        StageRegistry.STAGES,
        (
            Loader,
            Normalizer,
            TokenLengthSelector,
            Executor,
            SingleTurnClosedLoopScheduler,
            Metrics,
            Saver,
            Exporter,
        ),
    ):
        registry.register(stage=stage, name="test", description="test resource boundary")(factory)
    config = {
        "logging": {"level": "WARNING"},
        "pipeline": {stage: {"plugin": "test"} for stage in StageRegistry.STAGES},
    }
    config["pipeline"]["selector"]["settings"] = {
        "input_tokens_gt": 0,
        "output_tokens_lt": 2,
        "limit": 1,
    }
    config["pipeline"]["scheduler"]["settings"] = {
        "max_concurrency": 1,
        "stop": {"session_count": 1},
        "on_exhausted": "error",
    }
    return Coordinator(registry), config, closed, saved


async def test_run_and_trial_resources_close_once(tmp_path):
    coordinator, config, closed, saved = pipeline_resources()
    run = await coordinator.execute(config, base_dir=tmp_path)
    assert run.status == "succeeded"
    assert closed == {"source": 1, "runtime": 1, "collector": 1, "metrics": 1, "saver": 1}
    assert saved == ["succeeded"]
    for stage in StageRegistry.STAGES:
        assert run.event_counts[f"{stage}.completed"] == 1
        assert not run.event_counts.get(f"{stage}.failed", 0)
        assert not run.event_counts.get(f"{stage}.cancelled", 0)


@pytest.mark.parametrize("mode", ["closed", "open"])
async def test_omitted_stop_resolves_to_selector_session_count_before_persistence(
    tmp_path, mode
):
    coordinator, config, _, _ = pipeline_resources()
    if mode == "closed":
        config["pipeline"]["scheduler"]["settings"] = {"max_concurrency": 1}
    else:
        coordinator.registry.register(
            stage="scheduler", name="open", description="open-loop default stop"
        )(SingleTurnOpenLoopScheduler)
        config["pipeline"]["scheduler"] = {
            "plugin": "open",
            "settings": {"request_rate": 1000, "max_pending_requests": 1},
        }

    run = await coordinator.execute(config, base_dir=tmp_path)

    saver = coordinator.registry.resolve("saver", "test").entrypoint
    assert run.status == "succeeded"
    assert saver.written_trial_parameters
    for parameters in saver.written_trial_parameters:
        assert parameters["stop"] == {"session_count": 1}
        assert parameters["stop_source"] == "selector"
        assert "on_exhausted" not in parameters


@pytest.mark.parametrize("invalid", [False, True])
async def test_trial_request_parameters_are_validated_before_runtime(tmp_path, invalid):
    from perf_benchmark.pipeline.hooks import HookSpec

    coordinator, config, _, _ = pipeline_resources()
    calls = []
    retained = {}

    class Override:
        async def handle(self, event, payload, ctx):
            calls.append("hook")
            assert "parameters" not in payload
            retained.update({"messages": ["body"]} if invalid else {"thinking": {"enabled": False}})
            return {"request_parameters": retained}

    coordinator.hook_registry.register(HookSpec("override", lambda settings: Override(), "test"))
    executor = coordinator.registry.resolve("executor", "test").entrypoint

    @coordinator.registry.register(stage="executor", name="inspect", description="inspect Trial")
    class InspectExecutor:
        async def create_runtime(self, trial, ctx):
            calls.append("runtime")
            retained["thinking"]["enabled"] = True
            assert trial.parameters["max_concurrency"] == 1
            assert trial.parameters["request_parameters"] == {"thinking": {"enabled": False}}
            return await executor().create_runtime(trial, ctx)

    config["pipeline"]["executor"] = {"plugin": "inspect"}
    config["hooks"] = {"events": {"trial.before_start": [{"hook": "override"}]}}
    if invalid:
        with pytest.raises(ValueError, match="request_parameters cannot contain: messages"):
            await coordinator.execute(config, base_dir=tmp_path)
        assert calls == ["hook"]
    else:
        run = await coordinator.execute(config, base_dir=tmp_path)
        assert run.status == "succeeded"
        assert calls == ["hook", "runtime"]


async def test_configuration_constructs_only_selected_plugin_and_passes_settings(tmp_path):
    coordinator, config, _, _ = pipeline_resources()
    executor = coordinator.registry.resolve("executor", "test").entrypoint
    constructed = []
    bound_settings = []

    @coordinator.registry.register(
        stage="executor", name="selected", description="selected executor"
    )
    class SelectedExecutor:
        def __init__(self):
            constructed.append("selected")

        async def create_runtime(self, trial, ctx):
            bound_settings.append(dict(ctx.settings))
            return await executor().create_runtime(trial, ctx)

    @coordinator.registry.register(stage="executor", name="unused", description="unused executor")
    class UnusedExecutor:
        def __init__(self):
            pytest.fail("configuration did not select this executor")

    config["pipeline"]["executor"] = {"plugin": "selected", "settings": {"marker": "configured"}}
    assert constructed == []
    run = await coordinator.execute(config, base_dir=tmp_path)
    assert run.status == "succeeded"
    assert constructed == ["selected"]
    assert bound_settings == [{"marker": "configured"}]


@pytest.mark.parametrize("failure", ["runtime.prepare", "collector.finalize"])
async def test_original_failure_survives_collector_close_failure(tmp_path, failure):
    coordinator, config, closed, saved = pipeline_resources(fail=(failure, "collector.close"))
    with pytest.raises(ValueError, match=failure):
        await coordinator.execute(config, base_dir=tmp_path)
    assert closed == {"source": 1, "runtime": 1, "collector": 1, "metrics": 1, "saver": 1}
    assert saved[-1] == "failed"


async def test_cancelled_run_closes_acquired_resources_once(tmp_path):
    cancellation = CancellationToken()
    coordinator, config, closed, saved = pipeline_resources(cancel=cancellation)
    run = await coordinator.execute(config, base_dir=tmp_path, cancellation=cancellation)
    assert run.status == "cancelled"
    assert closed == {"source": 1, "runtime": 1, "collector": 1, "metrics": 1, "saver": 1}
    assert saved == ["cancelled"]


async def test_exporter_failure_updates_saved_run_and_closes_once(tmp_path):
    coordinator, config, closed, saved = pipeline_resources(fail="exporter")
    with pytest.raises(ValueError, match="exporter"):
        await coordinator.execute(config, base_dir=tmp_path)
    assert closed == {"source": 1, "runtime": 1, "collector": 1, "metrics": 1, "saver": 1}
    assert saved == ["succeeded", "failed"]


async def test_preparation_failure_closes_source_before_execution(tmp_path):
    coordinator, config, closed, saved = pipeline_resources(fail="normalization")
    with pytest.raises(ValueError, match="normalization"):
        await coordinator.execute(config, base_dir=tmp_path)
    assert closed == {"source": 1}
    assert saved == []


async def test_owned_close_finishes_once_despite_repeated_waiter_cancellation():
    import asyncio
    from contextlib import AsyncExitStack
    from perf_benchmark.pipeline.resources import own

    started, release = asyncio.Event(), asyncio.Event()
    closed = []

    async def close():
        started.set()
        await release.wait()
        closed.append("done")

    scope = AsyncExitStack()
    early_close = own(scope, close)
    closing = asyncio.create_task(early_close())
    await started.wait()
    closing.cancel()
    await asyncio.sleep(0)
    closing.cancel()
    await asyncio.sleep(0)
    assert not closing.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(closing, 1)
    await early_close()
    await scope.aclose()
    assert closed == ["done"]


async def test_primary_error_survives_multiple_close_errors_and_cancellation():
    import asyncio
    from contextlib import AsyncExitStack
    from perf_benchmark.pipeline.resources import own

    started, release = asyncio.Event(), asyncio.Event()
    closed = []
    primary = ValueError("original failure")

    async def first():
        started.set()
        await release.wait()
        closed.append("first")
        raise RuntimeError("first close")

    async def second():
        closed.append("second")
        raise RuntimeError("second close")

    async def run():
        async with AsyncExitStack() as scope:
            own(scope, second)
            own(scope, first)
            raise primary

    running = asyncio.create_task(run())
    await started.wait()
    running.cancel()
    await asyncio.sleep(0)
    running.cancel()
    release.set()
    with pytest.raises(ValueError, match="original failure") as retained:
        await asyncio.wait_for(running, 1)
    assert retained.value is primary
    assert closed == ["first", "second"]
    assert any("first close" in note for note in primary.__notes__)
    assert any("second close" in note for note in primary.__notes__)


async def test_scheduler_drains_workers_before_rethrowing_original_failure():
    import asyncio
    from types import SimpleNamespace
    from time import perf_counter_ns
    from perf_benchmark.core.models import Session, Trial, Turn
    from perf_benchmark.pipeline.payloads import PayloadRef
    from perf_benchmark.plugins.scheduler.single_turn_closed_loop._shared import (
        make_policy, run_workload, trial_parameters,
    )

    entered, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    closed = []
    primary = ValueError("producer failure")

    async def sessions():
        yield Session(
            id="session", turns=[Turn(request_payload_ref=PayloadRef(0, 1))]
        )
        await entered.wait()
        raise primary

    class Runner:
        async def run(self, session):
            entered.set()
            cleaning.set()
            await release.wait()
            closed.append(session.id)

        def scheduler_diagnostics(self, values):
            pass

    class Events:
        async def emit(self, *args, **kwargs):
            pass

    settings = {
        "max_concurrency": 1, "stop": {"session_count": 2}, "on_exhausted": "error"
    }
    parameters = trial_parameters(
        settings, "single-turn-closed-loop", max_concurrency=1, max_active_sessions=1
    )
    trial = Trial(id="trial", parameters=parameters)
    execution = SimpleNamespace(trial=trial, sessions=sessions(), runner=Runner())
    ctx = SimpleNamespace(cancellation=CancellationToken(), events=Events())
    policy = make_policy(settings, parameters, perf_counter_ns())
    running = asyncio.create_task(run_workload(execution, policy, ctx))
    await asyncio.wait_for(cleaning.wait(), 1)
    assert not running.done()
    release.set()
    with pytest.raises(ValueError, match="producer failure") as retained:
        await asyncio.wait_for(running, 1)
    assert retained.value is primary
    assert closed == ["session"]


async def test_scheduler_drain_cancels_blocked_producer_without_waiting_for_stop_slots():
    import asyncio
    from types import SimpleNamespace
    from time import perf_counter_ns
    from perf_benchmark.core.models import Session, Trial, Turn
    from perf_benchmark.pipeline.payloads import PayloadRef
    from perf_benchmark.plugins.scheduler.single_turn_closed_loop._shared import (
        make_policy, run_workload, trial_parameters,
    )

    third_offered = asyncio.Event()
    primary = ValueError("worker failure with full pending queue")

    async def sessions():
        for ordinal in range(3):
            if ordinal == 2:
                third_offered.set()
            yield Session(
                id=f"session-{ordinal}",
                turns=[Turn(request_payload_ref=PayloadRef(0, 1))],
            )

    class Runner:
        async def run(self, session):
            await third_offered.wait()
            raise primary

        def scheduler_diagnostics(self, values):
            pass

    class Events:
        async def emit(self, *args, **kwargs):
            pass

    settings = {
        "max_concurrency": 1,
        "stop": {"session_count": 3},
        "on_exhausted": "error",
    }
    parameters = trial_parameters(
        settings,
        "single-turn-closed-loop",
        max_concurrency=1,
        max_active_sessions=1,
    )
    trial = Trial(id="trial", parameters=parameters)
    execution = SimpleNamespace(trial=trial, sessions=sessions(), runner=Runner())
    ctx = SimpleNamespace(cancellation=CancellationToken(), events=Events())
    policy = make_policy(settings, parameters, perf_counter_ns())

    with pytest.raises(ValueError, match="worker failure with full pending queue") as retained:
        await asyncio.wait_for(run_workload(execution, policy, ctx), 1)
    assert retained.value is primary
