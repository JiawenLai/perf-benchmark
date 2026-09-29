"""Observation works with public records and read-only diagnostics, without SQLite internals."""
from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord
from tests.result_records import frozen_record

from perf_benchmark.pipeline.results.saver import SaverRuntime

import asyncio
from dataclasses import asdict, replace
from collections.abc import Mapping
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace

from aiohttp import ClientSession
import orjson
import pytest

pytest.importorskip("opentelemetry.sdk")
pytest.importorskip("prometheus_client")
pytest.importorskip("psutil")

from perf_benchmark.app.observe import serve
from perf_benchmark.core.models import Run, RequestMeasurements, freeze_snapshot
from perf_benchmark.pipeline.contracts import (
    AttemptResultRecord, ClockAnchor, MeasurementRecord, ObservationSettings,
    ResultChange, ResultCursor, ResultPage, ResultReader, SaverArtifact, SaverBackend, WriterSnapshot,
)
from perf_benchmark.pipeline.contracts.results import ComputedResultBatch
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.runtime.observation import ObservationRuntime
from perf_benchmark.integrations.observation_export import ResultObserver, SpanQueue, Telemetry
from prometheus_client import CollectorRegistry


async def test_observation_host_accepts_only_public_sink_and_snapshot_callbacks(monkeypatch):
    calls = []

    class Sink:
        __slots__ = ()
        artifact = SaverArtifact("results", "fixture")

        async def write_run_measurement(self, name, value):
            calls.append((name, value))

        async def flush(self):
            calls.append("flushed")

        def enable_diagnostics(self):
            return lambda: WriterSnapshot(2, 3, 4, .005)

    stdout = asyncio.StreamReader()
    run = Run(name="probe")
    stdout.feed_data(orjson.dumps({"status": "ready", "run_id": run.id, "port": 12345}) + b"\n")
    async def wait():
        await asyncio.Future()

    process = SimpleNamespace(stdout=stdout, returncode=None, wait=wait)

    async def spawn(*args, **kwargs):
        assert calls[0][0] == "observation" and calls[1] == "flushed"
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    runtime = ObservationRuntime(ObservationSettings(enabled=True))
    packets = []
    received = asyncio.Event()

    def notify(packet):
        packets.append(packet)
        received.set()

    monkeypatch.setattr(runtime, "notify", notify)
    runtime.watch("metrics", lambda: WriterSnapshot(5, 6, 7, .008))
    try:
        await runtime.start(Sink(), {"plugin": "fixture", "settings": {}}, run)
        await asyncio.wait_for(received.wait(), 3)
        assert packets[0]["writers"] == {
            "saver": asdict(WriterSnapshot(2, 3, 4, .005)),
            "metrics": asdict(WriterSnapshot(5, 6, 7, .008)),
        }
    finally:
        process.returncode = 0
        await runtime.close()


async def test_replacement_saver_reader_drives_live_observer_through_public_records(tmp_path, stage_context, monkeypatch):
    """In-process observer loop tests replacement; subprocess isolation has its own E2E."""
    saved = []
    run = Run(id="contract-run", name="replacement")
    location = tmp_path / "test-only-memory-reader"

    class Reader(ResultReader):
        def run_record(self, run_id):
            raise AssertionError("unexpected full Run read")

        def measurements(self, run_id, *, scope, scope_id):
            raise AssertionError("unexpected measurement read")

        def request_page(self, run_id, **kwargs):
            raise AssertionError("unexpected request read")

        def grouped_metrics(self, run_id, trial_id):
            raise AssertionError("unexpected grouped metric read")

        def metric_series(self, run_id, **kwargs):
            raise AssertionError("unexpected time series read")

        def sweep_records(self, run_id):
            raise AssertionError("unexpected sweep read")


        @property
        def location(self):
            return str(tmp_path / "test-only-memory-reader")

        def summary(self, run_id):
            raise NotImplementedError("Observer must use incremental public records")

        def trials(self, run_id):
            return ()

        def run_ids(self):
            return (run.id,)

        def turn_records(self, run_id):
            return ()

        def attempt_records(self, run_id):
            return ()

        def metric_windows(self, run_id, *, scope, scope_id):
            return ()

        def metric_points(self, run_id, *, scope, scope_id, window, names=None):
            return {}

        def comparison_points(self, run_id):
            return ()

        def read_changes(self, cursor=None, limit=500):
            after = cursor.sequence if cursor else 0
            current = tuple(saved)
            changes = tuple(ResultChange(index + 1,
                                         (record.scope, record.scope_id, record.name) if isinstance(record, MeasurementRecord)
                                         else (record.turn_id, record.attempt), record, index + 1, run.id,
                                         None if isinstance(record, MeasurementRecord) else "trial")
                            for index, record in enumerate(current[after:after + limit], after))
            return ResultPage(changes, ResultCursor("custom-reader", after + len(changes)),
                              len(current), "custom-metric-contract")

    class Backend(SaverBackend):
        artifact = SaverArtifact("results", str(location))

        def open(self):
            pass

        def write_batch(self, records):
            saved.extend(records)

        def finalize(self, run):
            return Reader()

        def close(self):
            pass

    class ReplacementSaver:
        def __init__(self, settings):
            assert settings == {}

        def create_backend(self, run, ctx):
            assert run.id == "contract-run"
            return Backend()

        def open_reader(self, location):
            assert location == str(tmp_path / "test-only-memory-reader")
            return Reader()

    registry = StageRegistry()
    registry.register(stage="saver", name="independent-store", description="test public reader",
                      settings_parser=lambda settings: settings)(ReplacementSaver)
    import perf_benchmark.plugins as catalog
    monkeypatch.setattr(catalog, "create_registry", lambda: registry)
    sink = await SaverRuntime.create(ReplacementSaver({}), run, stage_context("saver", run=run))
    await sink.write_run_measurement("observation", {"clock": asdict(ClockAnchor.capture())})
    sink.write_results(ComputedResultBatch(attempts=(frozen_record(AttemptResultRecord,
        "turn", "session", 1, "succeeded", None, None, RequestMeasurements(), {},
        {"e2e": ScalarMetricRecord("s", "available", None, "custom", {"value": .321})}, None, None, None, None, {},
    ),)))
    await sink.flush()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    short_socket_dir = tempfile.TemporaryDirectory(prefix="perf-sock-", dir="/tmp")
    snapshot_socket = str(Path(short_socket_dir.name) / "live.sock")
    args = SimpleNamespace(database=Path(location), saver_config=orjson.dumps({
        "plugin": "independent-store", "settings": {}}), parent_pid=None, control_fd=None, registration_id=None,
        snapshot_socket=snapshot_socket, display_pid=None, prometheus_url="http://127.0.0.1:9090")
    task = asyncio.create_task(serve(args, ObservationSettings(port=port, poll_seconds=.05)))
    try:
        async with asyncio.timeout(5):
            async with ClientSession() as client:
                while True:
                    if task.done():
                        await task
                    try:
                        async with client.get(f"http://127.0.0.1:{port}/metrics") as response:
                            text = await response.text()
                        if 'perf_benchmark_observer_sequence 2.0' in text:
                            break
                    except OSError:
                        pass
                    await asyncio.sleep(.02)
            assert "perf_benchmark_observer_sequence 2.0" in text
            from aiohttp import UnixConnector
            async with ClientSession(connector=UnixConnector(path=snapshot_socket)) as client:
                async with client.get("http://localhost/snapshot") as response:
                    live = await response.json()
            assert live["sequence"] == 2
            assert live["counts"]["trial"]["attempt"]["succeeded"] == 1
        assert "perf_benchmark_trace_available 0.0" in text
        assert 'perf_benchmark_e2e_seconds_sum{run="contract-run",scope="attempt",status="succeeded",trial="trial"} 0.321' in text
        assert isinstance(saved[0], MeasurementRecord)
        snapshot = saved[0].value
        assert isinstance(snapshot, Mapping)
        with pytest.raises(TypeError):
            snapshot["clock"]["monotonic_ns"] = 0
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not Path(snapshot_socket).exists()
        short_socket_dir.cleanup()
        await sink.close()


async def test_request_change_requires_trial_identity_and_uses_envelope_run_identity():
    registry = CollectorRegistry()
    telemetry = Telemetry(registry)
    observer = ResultObserver(telemetry, SpanQueue(None, telemetry), ObservationSettings())
    record = AttemptResultRecord("turn", "session", 1, "succeeded", None, None,
                                 freeze_snapshot(asdict(RequestMeasurements())), {}, {}, None, None, None, None, {})
    change = ResultChange(1, ("turn", 1), record, 1, "run-from-envelope")
    page = ResultPage((change,), ResultCursor("custom", 1), 1, "custom-contract")
    with pytest.raises(ValueError, match="Trial identity"):
        await observer.consume(page)
    observer = ResultObserver(telemetry, SpanQueue(None, telemetry), ObservationSettings())
    await observer.consume(replace(page, changes=(replace(change, trial_id="trial"),)))
    assert registry.get_sample_value("perf_benchmark_completed_total", {
        "run": "run-from-envelope", "trial": "trial", "scope": "attempt", "status": "succeeded"}) == 1
