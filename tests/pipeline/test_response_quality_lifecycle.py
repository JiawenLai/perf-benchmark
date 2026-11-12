"""Quality work is optional and finishes before result sealing, after load."""
import asyncio
from datetime import datetime, timezone
import sys
from types import SimpleNamespace

import pytest

from perf_benchmark.pipeline.contracts.response_quality import QualityIdentity, ResponseQualityFact
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver, archive
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from tests.core.test_response_quality_settings import enabled_config
from tests.pipeline.test_resources import pipeline_resources


@pytest.fixture(autouse=True)
def isolated_sealing(tmp_path, monkeypatch):
    root = tmp_path / "sealing"
    root.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: root)


def pipeline(tmp_path):
    coordinator, config, closed, saved = pipeline_resources()
    coordinator.registry.register(stage="saver", name="test", description="quality test",
                                  settings_parser=lambda value: value, replace=True)(SQLiteSaver)
    coordinator.registry.register(stage="metrics", name="test", description="quality test",
                                  settings_parser=lambda value: value, replace=True)(StandardMetrics)
    config["pipeline"]["saver"]["settings"] = {"path": str(tmp_path / "run.db")}
    return coordinator, config, closed


async def test_disabled_never_constructs_quality_resources(tmp_path, monkeypatch):
    coordinator, config, closed = pipeline(tmp_path)

    class Forbidden:
        @classmethod
        async def create(cls, *args, **kwargs):
            pytest.fail("disabled quality constructed resources")

    monkeypatch.setitem(sys.modules, "perf_benchmark.runtime.response_quality",
                        SimpleNamespace(ResponseQualityRuntime=Forbidden))
    run = await coordinator.execute(config, base_dir=tmp_path)
    reader = await asyncio.to_thread(SQLiteResultReader, tmp_path / "run.db")
    assert run.status == "succeeded" and closed["runtime"] == 1
    assert await asyncio.to_thread(reader.quality_summary, run.id) == ()
    assert not list(tmp_path.glob("*spool*"))


async def test_invalid_quality_fails_before_any_pipeline_resources(tmp_path):
    coordinator, config, closed = pipeline(tmp_path)
    config["response_quality"] = {"enabled": True}
    with pytest.raises(ValueError, match="explicit"):
        await coordinator.execute(config, base_dir=tmp_path)
    assert not closed and not (tmp_path / "run.db").exists()


async def test_checker_config_committed_before_execution_and_quality_drains_before_archive(tmp_path, monkeypatch):
    coordinator, config, closed = pipeline(tmp_path)
    config["response_quality"] = enabled_config()
    closing, release = asyncio.Event(), asyncio.Event()
    instances = []

    class Worker:
        native_budget = None

        @classmethod
        async def create(cls, settings, run_id, sink):
            self = cls()
            self.settings, self.run_id, self.sink = settings, run_id, sink
            self.receipts, self.offers = [], []
            reader = await asyncio.to_thread(SQLiteResultReader, tmp_path / "run.db")
            persisted = await asyncio.to_thread(reader.measurements, run_id, scope="run", scope_id=run_id)
            assert persisted["response_quality"]["checkers"][0]["checker_id"] == "rules"
            instances.append(self)
            return self

        def offer(self, trial_id, session_id, turn_id, attempt_no, *, handle, complete, reason):
            assert handle is None
            self.offers.append((turn_id, attempt_no, reason))
            checker = self.settings.checkers()[0]
            fact = ResponseQualityFact(QualityIdentity(self.run_id, trial_id, session_id, turn_id, attempt_no),
                **checker, status="error", complete=False, input_chars=0, checked_chars=0,
                reason_codes=("execution_error",), started_ns=1, finished_ns=1)
            self.receipts.append(self.sink.write_quality(fact))

        async def close(self, *, cancelled=False, finished_at=None):
            assert finished_at == self.sink.run.finished_at
            assert closed["runtime"] == 1
            assert self.sink.run.measurements.stages["metrics"].status == "completed"
            assert self.sink.run.finished_at is not None
            assert datetime.fromisoformat(self.sink.run.finished_at) <= datetime.now(timezone.utc)
            closing.set()
            await release.wait()
            await asyncio.gather(*(asyncio.wrap_future(receipt) for receipt in self.receipts))

        def diagnostics(self):
            return {"phase": "collecting", "pending": len(self.receipts)}

    monkeypatch.setitem(sys.modules, "perf_benchmark.runtime.response_quality",
                        SimpleNamespace(ResponseQualityRuntime=Worker))
    task = asyncio.create_task(coordinator.execute(config, base_dir=tmp_path))
    try:
        await asyncio.wait_for(closing.wait(), 5)
        assert not task.done()
        assert not archive.archive_path(tmp_path / "run.db").exists()
        assert len(instances) == 1 and len(instances[0].offers) == 1
    finally:
        release.set()
    run = await task
    assert run.status == "succeeded"
    reader = await asyncio.to_thread(SQLiteResultReader, tmp_path / "run.db")
    summaries = await asyncio.to_thread(reader.quality_summary, run.id)
    assert (summaries[0].expected_count, summaries[0].recorded_count, summaries[0].error_count,
            summaries[0].missing_count) == (1, 1, 1, 0)
    assert archive.archive_path(tmp_path / "run.db").exists()


async def test_quality_cleanup_failure_still_preserves_failed_run(tmp_path, monkeypatch):
    coordinator, config, _ = pipeline(tmp_path)
    config["response_quality"] = enabled_config()
    ended = []

    class BrokenCleanup:
        native_budget = None

        @classmethod
        async def create(cls, *args):
            self = cls()
            self.sink = args[2]
            return self

        def offer(self, *args, **kwargs):
            pass

        async def close(self, **kwargs):
            ended.append((self.sink.run.finished_at, self.sink.run.measurements.lifecycle.completed_ns))
            raise RuntimeError("quality cleanup failed")

    monkeypatch.setitem(sys.modules, "perf_benchmark.runtime.response_quality",
                        SimpleNamespace(ResponseQualityRuntime=BrokenCleanup))
    with pytest.raises(RuntimeError, match="quality cleanup failed"):
        await coordinator.execute(config, base_dir=tmp_path)
    reader = await asyncio.to_thread(SQLiteResultReader, tmp_path / "run.db")
    run_id = (await asyncio.to_thread(reader.run_ids))[0]
    record = await asyncio.to_thread(reader.run_record, run_id)
    assert record.status == "failed"
    assert "quality cleanup failed" in record.error
    measurements = await asyncio.to_thread(reader.measurements, run_id, scope="run", scope_id=run_id)
    assert len(ended) == 1
    assert (record.finished_at, measurements["lifecycle"]["completed_ns"]) == ended[0]


async def test_cancelling_quality_drain_preserves_execution_end_clocks(tmp_path, monkeypatch):
    from perf_benchmark.runtime.cancellation import CancellationToken

    coordinator, config, _ = pipeline(tmp_path)
    config["response_quality"] = enabled_config()
    token = CancellationToken()
    closing, release = asyncio.Event(), asyncio.Event()
    ended = []

    class Worker:
        native_budget = None

        @classmethod
        async def create(cls, settings, run_id, sink):
            self = cls()
            self.sink = sink
            return self

        def offer(self, *args, **kwargs):
            pass

        async def close(self, **kwargs):
            ended.append((self.sink.run.finished_at, self.sink.run.measurements.lifecycle.completed_ns))
            closing.set()
            await release.wait()

    monkeypatch.setitem(sys.modules, "perf_benchmark.runtime.response_quality",
                        SimpleNamespace(ResponseQualityRuntime=Worker))
    task = asyncio.create_task(coordinator.execute(config, base_dir=tmp_path, cancellation=token))
    try:
        await asyncio.wait_for(closing.wait(), 5)
        token.cancel("quality drain cancelled")
        task.cancel()
    finally:
        release.set()
    run = await task
    assert run.status == "cancelled"
    reader = await asyncio.to_thread(SQLiteResultReader, tmp_path / "run.db")
    record = await asyncio.to_thread(reader.run_record, run.id)
    measurements = await asyncio.to_thread(reader.measurements, run.id, scope="run", scope_id=run.id)
    assert len(ended) == 1
    assert (record.finished_at, measurements["lifecycle"]["completed_ns"]) == ended[0]


@pytest.mark.parametrize(('failure', 'close_failure'), [
    ('runtime', False), ('cancel', False), ('metrics_finalize', False),
    ('runtime', True), ('metrics_finalize', True),
])
async def test_partial_results_close_metrics_before_quality_and_saver(
    tmp_path, monkeypatch, failure, close_failure,
):
    from perf_benchmark.pipeline.results.metrics import MetricsRuntime
    from perf_benchmark.pipeline.results.saver import SaverRuntime
    from perf_benchmark.runtime.cancellation import CancellationToken

    coordinator, config, closed = pipeline(tmp_path)
    config['response_quality'] = enabled_config()
    token = CancellationToken()
    order, ended = [], []
    primary = ValueError('original ' + failure)
    close_error = RuntimeError('metrics close secondary')
    original_create = MetricsRuntime.create
    original_finalize = MetricsRuntime.finalize
    original_saver_finalize = SaverRuntime.finalize

    async def finalize_metrics(self, run):
        order.append('metrics.finalize')
        if failure == 'metrics_finalize':
            raise primary
        return await original_finalize(self, run)

    async def create_metrics(cls, *args, **kwargs):
        runtime = await original_create(*args, **kwargs)
        original_close = runtime.close
        async def close_metrics():
            await original_close()
            order.append('metrics.closed')
            if close_failure:
                raise close_error
        runtime.close = close_metrics
        return runtime

    async def finalize_saver(self, run):
        order.append('saver.finalize')
        return await original_saver_finalize(self, run)

    monkeypatch.setattr(MetricsRuntime, 'finalize', finalize_metrics)
    monkeypatch.setattr(MetricsRuntime, 'create', classmethod(create_metrics))
    monkeypatch.setattr(SaverRuntime, 'finalize', finalize_saver)
    if failure == 'runtime':
        original_executor = coordinator.registry.resolve('executor', 'test').factory
        class InterruptedExecutor(original_executor):
            async def create_runtime(self, trial, ctx):
                runtime = await super().create_runtime(trial, ctx)
                async def prepare():
                    raise primary
                runtime.prepare = prepare
                return runtime
        coordinator.registry.register(stage='executor', name='test', description='early exit',
            settings_parser=lambda value: value, replace=True)(InterruptedExecutor)
    elif failure == 'cancel':
        original_scheduler = coordinator.registry.resolve('scheduler', 'test')
        class CancelledScheduler(original_scheduler.factory):
            async def schedule(self, controller, ctx):
                await super().schedule(controller, ctx)
                token.cancel('requested cancellation')
                raise asyncio.CancelledError()
        coordinator.registry.register(stage='scheduler', name='test', description='cancel after drain',
            settings_parser=original_scheduler.settings_parser, replace=True)(CancelledScheduler)

    class Worker:
        native_budget = None

        @classmethod
        async def create(cls, settings, run_id, sink):
            self = cls()
            self.sink = sink
            return self

        def offer(self, *args, **kwargs):
            pass

        async def close(self, *, cancelled=False, finished_at=None):
            order.append('quality.close')
            assert finished_at == self.sink.run.finished_at
            ended.append((finished_at, self.sink.run.measurements.lifecycle.completed_ns))

    monkeypatch.setitem(sys.modules, 'perf_benchmark.runtime.response_quality',
                        SimpleNamespace(ResponseQualityRuntime=Worker))
    if failure == 'cancel':
        run = await coordinator.execute(config, base_dir=tmp_path, cancellation=token)
        assert run.status == 'cancelled'
    else:
        with pytest.raises(ValueError) as raised:
            await coordinator.execute(config, base_dir=tmp_path, cancellation=token)
        assert raised.value is primary
        if close_failure:
            assert any('metrics close secondary' in note for note in primary.__notes__)
    assert order.count('metrics.closed') == 1
    assert order.count('quality.close') == 1
    assert order.index('metrics.finalize') < order.index('metrics.closed')
    assert order.index('metrics.closed') < order.index('quality.close') < order.index('saver.finalize')
    assert closed['runtime'] == 1
    reader = await asyncio.to_thread(SQLiteResultReader, tmp_path / 'run.db')
    run_id = (await asyncio.to_thread(reader.run_ids))[0]
    record = await asyncio.to_thread(reader.run_record, run_id)
    assert record.status == ('cancelled' if failure == 'cancel' else 'failed')
    if failure != 'cancel':
        assert 'original ' + failure in record.error
    measurements = await asyncio.to_thread(reader.measurements, run_id, scope='run', scope_id=run_id)
    assert (record.finished_at, measurements['lifecycle']['completed_ns']) == ended[0]
