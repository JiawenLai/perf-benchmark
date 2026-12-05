
from perf_benchmark.pipeline.results.saver import SaverRuntime
import asyncio
from dataclasses import replace
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.contracts import ObservationSettings
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.observation import ObservationRuntime


def test_disabled_process_does_not_import_optional_sdks():
    code = """
import sys, importlib.abc, tempfile
from pathlib import Path
from datetime import datetime, timedelta
class NoSDK(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(('opentelemetry.sdk', 'prometheus_client', 'psutil')):
            raise ModuleNotFoundError(fullname)
sys.meta_path.insert(0, NoSDK())
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.runtime.observation import ObservationRuntime
from perf_benchmark.pipeline.contracts import ObservationSettings
from perf_benchmark.pipeline.contracts.results import RunRecord, MeasurementRecord, MetricPoint
from perf_benchmark.pipeline.results.saver import _snapshot
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.core.models import Run
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import cleanup, archive_path
from perf_benchmark.plugins.saver.sqlite import archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import analyze
ObservationRuntime.validate(ObservationSettings())
with tempfile.TemporaryDirectory() as root:
    coordination = Path(root) / 'coordination'
    coordination.mkdir()
    archive._sealing_root = lambda: coordination
    path = Path(root) / 'run.sqlite'
    run = Run(name='closed observation')
    run.prepare(); run.start()
    backend = SQLiteSaver({'path':str(path)}).create_backend(_snapshot(RunRecord,run), SaverContext(Path(root),CancellationToken()))
    backend.open()
    backend.write_batch((MeasurementRecord(run.id,'run',run.id,'observation_mode',{'enabled':False}),
        MetricPoint('run',run.id,'overall','fixture','value',1.,'s','fixture-v1','available',None,'fixture')))
    run.finish()
    backend.finalize(_snapshot(RunRecord,run))
    backend.close()
    directory = archive_path(path)
    assert SQLiteSaver.open_reader(str(directory)).summary(run.id)['metric_count'] == 1
    assert cleanup(directory, now=datetime.fromisoformat(run.finished_at)+timedelta(days=7))['state'] == 'detail_expired'
    assert not path.exists() and not (directory/'details').exists()
    assert analyze([directory], 'SELECT value,unit FROM metrics')['items'] == [{'value':1.,'unit':'s'}]
assert not any(name.startswith(('opentelemetry.sdk', 'prometheus_client', 'psutil')) for name in sys.modules)
"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).resolve().parents[2])


async def test_disabled_runtime_allocates_no_process_socket_or_probe():
    runtime = ObservationRuntime(ObservationSettings())
    sink = AsyncMock()
    await runtime.start(sink, None, None)
    sink.write_run_measurement.assert_awaited_once()
    name, measurement = sink.write_run_measurement.await_args.args
    assert name == "observation"
    assert measurement["settings"]["enabled"] is False
    assert measurement["settings"]["trace_mode"] == "benchmark"
    assert measurement["clock"]["uncertainty_ns"] >= 0
    runtime.watch("metrics", lambda: pytest.fail("disabled observation must not sample"))
    assert not runtime.sources
    await runtime.close()
    await runtime.close()
    assert runtime.process is runtime.channel is runtime.task is None


async def test_cancellation_reaps_an_unresponsive_observer(tmp_path):
    runtime = ObservationRuntime(ObservationSettings(enabled=True, discovery_dir=tmp_path))
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)")
    runtime.process = process
    token = CancellationToken()
    token.cancel("user_cancelled")
    try:
        await asyncio.wait_for(runtime.close(cancellation=token), 5)
        assert process.returncode is not None and process.returncode != 0
        assert runtime.closed and runtime.degraded and runtime.summary is None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def test_missing_optional_dependencies_fail_explicitly(monkeypatch):
    import perf_benchmark.runtime.observation as host
    monkeypatch.setattr(host, "find_spec", lambda name: None)
    with pytest.raises(ValueError, match="extra observation"):
        host.ObservationRuntime.validate(ObservationSettings(enabled=True))


@pytest.mark.parametrize("mode,export,requires_sdk", [
    ("benchmark", True, False), ("observe", False, True), ("debug", False, True),
    ("observe", True, True), ("debug", True, True),
])
def test_trace_sdk_is_required_for_constructing_trace_modes(monkeypatch, mode, export, requires_sdk):
    import perf_benchmark.runtime.observation as host
    probed = []

    def installed(name):
        probed.append(name)
        return None if name.startswith("opentelemetry") else object()

    monkeypatch.setattr(host, "find_spec", installed)
    settings = ObservationSettings(enabled=True, trace_mode=mode, trace_export=export)
    if requires_sdk:
        with pytest.raises(ValueError, match="extra observation"):
            host.ObservationRuntime.validate(settings)
    else:
        host.ObservationRuntime.validate(settings)
        assert probed == ["prometheus_client", "psutil"]


def test_no_export_mode_does_not_require_otlp_exporter(monkeypatch):
    import perf_benchmark.runtime.observation as host
    probed = []

    def installed(name):
        probed.append(name)
        return None if name.startswith("opentelemetry.exporter") else object()

    monkeypatch.setattr(host, "find_spec", installed)
    host.ObservationRuntime.validate(ObservationSettings(enabled=True, trace_mode="observe", trace_export=False))
    assert probed == ["prometheus_client", "psutil", "opentelemetry.sdk"]


@pytest.mark.parametrize("mode", ["benchmark", "observe"])
def test_non_debug_modes_do_not_serialize_or_send_output_events(monkeypatch, mode):
    runtime = ObservationRuntime(ObservationSettings(enabled=True, trace_mode=mode))
    monkeypatch.setattr(runtime, "notify", lambda *a, **k: pytest.fail("output events must not enter IPC"))
    runtime.sampled_output(object())
    assert runtime.outputs_sent == runtime.outputs_dropped == 0


def test_full_notification_socket_is_lossy_and_nonblocking():
    runtime = ObservationRuntime(ObservationSettings(enabled=True))
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    parent.setblocking(False)
    runtime.channel = parent
    try:
        for _ in range(10000):
            runtime.notify({"lag_seconds": .01})
        assert runtime.dropped > 0
    finally:
        parent.close()
        child.close()


@pytest.mark.parametrize("header", ["traceparent", "TraceParent", "tracestate"])
def test_managed_http_trace_header_conflicts_fail_at_binding_validation(header):
    from perf_benchmark.plugins import create_registry
    binding = create_registry().bind("executor", "openai-chat", {
        "base_url": "http://127.0.0.1:9", "model": "unused", "extra_headers": {header: "unrelated"},
    })
    from perf_benchmark.pipeline.contracts.executor import ExecutorPlugin
    assert isinstance(binding.plugin, ExecutorPlugin)
    with pytest.raises(ValueError, match="trace headers"):
        binding.plugin.validate_observation()


async def test_port_conflict_is_a_startup_failure(tmp_path, stage_context):
    pytest.importorskip("opentelemetry.sdk")
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    run = Run(name="conflict")
    settings = {"path": str(tmp_path / "run.db")}
    sink = await SaverRuntime.create(SQLiteSaver(settings), run, stage_context("saver", run=run))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        runtime = ObservationRuntime(replace(ObservationSettings(), enabled=True, port=listener.getsockname()[1]))
        try:
            with pytest.raises(RuntimeError, match="startup failed"):
                await asyncio.wait_for(runtime.start(sink, {"plugin": "sqlite", "settings": settings}, run), 10)
            assert runtime.process is not None
            assert runtime.closed and runtime.process.returncode is not None
        finally:
            await runtime.close()
            await sink.close()


async def test_child_exit_does_not_fail_or_prevent_result_commits(tmp_path, stage_context):
    pytest.importorskip("opentelemetry.sdk")
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    run = Run(name="observer-exit")
    run.prepare()
    run.start()
    settings = {"path": str(tmp_path / "run.db")}
    sink = await SaverRuntime.create(SQLiteSaver(settings), run, stage_context("saver", run=run))
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    runtime = ObservationRuntime(ObservationSettings(enabled=True, port=port))
    try:
        await runtime.start(sink, {"plugin": "sqlite", "settings": settings}, run)
        assert runtime.process is not None
        runtime.process.kill()
        await runtime.process.wait()
        await asyncio.wait_for(asyncio.shield(runtime.task), .5)
        assert run.status == "running"
        run.finish()
        reader = await sink.finalize(run)
        assert (await asyncio.to_thread(reader.summary, run.id))["status"] == "succeeded"
        assert runtime.degraded and run.diagnostics
    finally:
        await runtime.close()
        await sink.close()


async def test_cancel_sampler_releases_exit_waiter_without_stopping_child(monkeypatch):
    from types import SimpleNamespace

    entered, released = asyncio.Event(), asyncio.Event()

    async def wait():
        entered.set()
        try:
            await asyncio.Future()
        finally:
            released.set()

    runtime = ObservationRuntime(ObservationSettings(enabled=True))
    runtime.process = SimpleNamespace(wait=wait, returncode=None)
    task = asyncio.create_task(runtime._sample(Run(name="cancel-sampler")))
    await asyncio.wait_for(entered.wait(), .5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert released.is_set()
    assert not runtime.degraded


async def test_real_subprocess_sampler_keeps_one_exit_waiter():
    runtime = ObservationRuntime(ObservationSettings(enabled=True))
    runtime.process = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(30)")
    task = asyncio.create_task(runtime._sample(Run(name="bounded-process-waiter")))
    try:
        await asyncio.sleep(1.2)
        # CPython keeps cancelled Process.wait() futures until child exit. Sampling
        # must keep one persistent waiter instead of creating one each interval.
        assert len(runtime.process._transport._exit_waiters) <= 1
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        if runtime.process.returncode is None:
            runtime.process.terminate()
        await asyncio.wait_for(runtime.process.wait(), 5)
