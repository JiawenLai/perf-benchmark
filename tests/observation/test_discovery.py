"""Concurrent observers publish isolated, immutable Run associations and clean up."""

from perf_benchmark.pipeline.results.saver import SaverRuntime

import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import signal
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.pipeline.contracts.results import MeasurementRecord
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.observation import ObservationRuntime
from perf_benchmark.runtime.observation_discovery import DiscoveryRegistration
from tests.observation.test_direct_scrape_live import fixture, run_config


def configuration(directory):
    return {
        "enabled": True, "port": 0, "discovery_dir": str(directory),
        "targets": {
            "engines": [{"address": "inference.internal:8000", "service_name": "inference",
                         "engine": "vllm", "model": "model-a"}],
            "gpu": [{"address": "gpu.internal:9400", "service_name": "dcgm"}],
            "profiles": [{"address": "profiler.internal:6060", "service_name": "app"}],
        },
    }


def test_targets_are_frozen_serializable_and_relative_to_run_yaml(tmp_path):
    raw = configuration("discovery")
    settings = ObservationSettings.parse(raw, base_dir=tmp_path)
    raw["targets"]["engines"][0]["model"] = "changed"
    assert settings.targets.engines[0].model == "model-a"
    assert settings.discovery_dir == str(tmp_path / "discovery")
    assert ObservationSettings.parse(asdict(settings)) == settings
    with pytest.raises(AttributeError):
        setattr(settings.targets.gpu[0], "address", "other:9400")


@pytest.mark.parametrize("change", [
    {"discovery_dir": ""}, {"advertise_host": "http://host:123"},
    {"advertise_host": "0.0.0.0"}, {"targets": {"unknown": []}},
    {"targets": {"gpu": "gpu:9400"}},
    {"targets": {"gpu": [{"address": "user:secret@host:9400", "service_name": "gpu"}]}},
    {"targets": {"engines": [{"address": "host:80/metrics?key=secret", "service_name": "engine"}]}},
    {"targets": {"engines": [{"address": "host:80", "service_name": "engine", "token": "secret"}]}},
    {"targets": {"profiles": [{"address": "host:0", "service_name": "pprof"}]}},
    {"targets": {"profiles": [{"address": "host:80", "service_name": "pprof", "metrics_path": "/wrong"}]}},
    {"targets": {"profiles": [{"address": "host:80", "service_name": ""}]}},
])
def test_invalid_targets_fail_before_observer_start(tmp_path, change):
    with pytest.raises((TypeError, ValueError)):
        ObservationSettings.parse({**configuration(tmp_path), **change})


def test_targets_require_explicit_discovery_directory(tmp_path):
    raw = configuration(tmp_path)
    raw.pop("discovery_dir")
    with pytest.raises(ValueError, match="requires discovery_dir"):
        ObservationSettings.parse(raw)


def test_failed_publication_removes_only_own_files(tmp_path, monkeypatch):
    first, second = DiscoveryRegistration(str(tmp_path)), DiscoveryRegistration(str(tmp_path))
    second.publish({"benchmark": []})
    replace = Path.replace

    def fail_second(path, destination):
        if "gpu" in path.name:
            raise OSError("fixture write failure")
        return replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail_second)
    with pytest.raises(OSError):
        first.publish({"benchmark": [], "gpu": []})
    assert [path.name for path in tmp_path.iterdir()] == [f"{second.identity}.benchmark.json"]


async def test_two_live_runs_use_atomic_dynamic_ports_and_isolated_registration(tmp_path, stage_context):
    pytest.importorskip("opentelemetry.sdk")
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    directory = tmp_path / "targets"
    resources = []

    async def start(name):
        run = Run(name=name)
        saver = {"path": str(tmp_path / f"{name}.db")}
        sink = await SaverRuntime.create(SQLiteSaver(saver), run, stage_context("saver", run=run))
        runtime = ObservationRuntime(ObservationSettings.parse(configuration(directory)))
        resources.append((run, sink, runtime))
        await runtime.start(sink, {"plugin": "sqlite", "settings": saver}, run)
        return run, sink, runtime

    try:
        first, second = await asyncio.gather(start("first"), start("second"))
        assert first[2].port != second[2].port
        assert len(list(directory.glob("*.json"))) == 8
        async with ClientSession() as client:
            for run, sink, runtime in (first, second):
                prefix = directory / runtime.registration.identity
                for kind in ("benchmark", "engines", "gpu", "profiles"):
                    targets = json.loads(Path(f"{prefix}.{kind}.json").read_text())
                    assert targets[0]["labels"]["benchmark_run_id"] == run.id
                    assert targets[0]["labels"]["observer_id"] == runtime.registration.identity
                    if kind == "engines":
                        assert targets[0]["labels"]["benchmark_model"] == "model-a"
                        assert targets[0]["labels"]["benchmark_engine"] == "vllm"
                        assert "model" not in targets[0]["labels"]
                async with client.get(f"http://127.0.0.1:{runtime.port}/metrics") as response:
                    assert response.status == 200
                    assert "perf_benchmark_observer_ready 1.0" in await response.text()
                reader = await sink.finalize(run)
                page = await asyncio.to_thread(reader.read_updates)
                stored = next(c.record.value for c in page.updates if isinstance(c.record, MeasurementRecord) and c.record.name == "observation")
                from collections.abc import Mapping
                assert isinstance(stored, Mapping)
                assert stored["settings"]["targets"]["engines"][0]["model"] == "model-a"
        assert first[2].process is not None
        first[2].process.kill()
        await first[2].process.wait()
        async with asyncio.timeout(3):
            while list(directory.glob(f"{first[2].registration.identity}.*")):
                await asyncio.sleep(.05)
        assert len(list(directory.glob("*.json"))) == 4
        await second[2].close()
        assert not list(directory.glob("*.json"))
    finally:
        await asyncio.gather(*(runtime.close() for _, _, runtime in resources))
        await asyncio.gather(*(sink.close() for _, sink, _ in resources))


def test_replay_does_not_register_live_remote_services(tmp_path):
    from perf_benchmark.app.observe import discovery_targets

    settings = ObservationSettings.parse(configuration(tmp_path))
    targets = discovery_targets(settings, "historical", 12345, "observer", replay=True)
    assert targets["benchmark"][0]["labels"]["observer_replay"] == "1"
    assert all(targets[kind] == [] for kind in ("engines", "gpu", "profiles"))


def test_shared_gpu_binding_does_not_register_a_per_run_gpu_target(tmp_path):
    from perf_benchmark.app.observe import discovery_targets

    settings = ObservationSettings.parse({
        "discovery_dir": str(tmp_path), "targets": {"shared_gpu": ["lab"]},
    })
    targets = discovery_targets(settings, "run", 12345, "observer", replay=False)
    assert targets["benchmark"][0]["labels"]["benchmark_run_id"] == "run"
    assert targets["gpu"] == []
    assert "shared_gpu" not in targets


async def test_registration_failure_is_a_startup_failure(tmp_path, stage_context):
    pytest.importorskip("opentelemetry.sdk")
    pytest.importorskip("prometheus_client")
    directory = tmp_path / "not-a-directory"
    directory.write_text("preserve existing file")
    run = Run(name="registration-failure")
    saver = {"path": str(tmp_path / "run.db")}
    sink = await SaverRuntime.create(SQLiteSaver(saver), run, stage_context("saver", run=run))
    runtime = ObservationRuntime(ObservationSettings.parse(configuration(directory)))
    try:
        with pytest.raises(RuntimeError, match="Observer startup failed"):
            await asyncio.wait_for(runtime.start(sink, {"plugin": "sqlite", "settings": saver}, run), 10)
        assert runtime.process is not None
        assert runtime.closed and runtime.process.returncode is not None
        assert directory.read_text() == "preserve existing file"
    finally:
        await runtime.close()
        await sink.close()


async def test_registration_cleanup_error_stays_diagnostic(tmp_path, monkeypatch, caplog):
    runtime = ObservationRuntime(ObservationSettings(enabled=True, discovery_dir=str(tmp_path)))
    runtime.registration.publish({"benchmark": [], "gpu": []})
    blocked = tmp_path / f"{runtime.registration.identity}.benchmark.json"
    unlink = Path.unlink

    def remove(path, *args, **kwargs):
        if path == blocked:
            raise PermissionError("discovery mount rejected unlink")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", remove)
    await runtime.close()
    assert runtime.closed and runtime.degraded
    assert "discovery" in caplog.text and "PermissionError" in caplog.text
    assert list(tmp_path.glob("*.json")) == [blocked]


async def test_registration_listing_error_stays_diagnostic(tmp_path, monkeypatch, caplog):
    runtime = ObservationRuntime(ObservationSettings(enabled=True, discovery_dir=str(tmp_path)))
    runtime.registration.publish({"benchmark": []})
    iterdir = Path.iterdir

    def list_directory(path):
        if path == tmp_path:
            raise PermissionError("discovery mount rejected listing")
        return iterdir(path)

    monkeypatch.setattr(Path, "iterdir", list_directory)
    await runtime.close()
    assert runtime.closed and runtime.degraded
    assert "Observer discovery cleanup failed" in caplog.text


async def test_registration_cleanup_error_preserves_succeeded_run_and_turn(tmp_path, monkeypatch, capfd):
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    targets = tmp_path / "targets"
    remove = DiscoveryRegistration.remove

    def fail_host_cleanup(registration):
        if registration.directory == targets:
            raise PermissionError("discovery mount rejected cleanup")
        remove(registration)

    monkeypatch.setattr(DiscoveryRegistration, "remove", fail_host_cleanup)
    async with TestServer(fixture({"reply_delay": 0})) as server:
        config = run_config(tmp_path, server.port, "127.0.0.1", targets)
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == "succeeded"
    reader = SQLiteResultReader(tmp_path / "run.db")
    assert reader.run_record(run.id).status == "succeeded"
    assert [turn["status"] for turn in reader.iter_turn_records(run.id)] == ["succeeded"]
    assert "Observer discovery cleanup failed" in capfd.readouterr().err


@pytest.mark.parametrize("poll_seconds,shutdown", [(60, "normal"), (2, "saturated"), (60, "cancel_during_scrape")])
async def test_observer_shutdown_catches_up_without_commit_hints(tmp_path, stage_context, poll_seconds, shutdown):
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    run = Run(name="observer-shutdown")
    run.prepare()
    run.start()
    saver = {"path": str(tmp_path / "run.db")}
    sink = await SaverRuntime.create(SQLiteSaver(saver), run, stage_context("saver", run=run))
    runtime = ObservationRuntime(ObservationSettings(enabled=True, poll_seconds=poll_seconds))
    try:
        await runtime.start(sink, {"plugin": "sqlite", "settings": saver}, run)
        run.finish()
        reader = await sink.finalize(run)
        await sink.flush()
        final_page = await asyncio.to_thread(reader.read_updates)
        process = runtime.process
        assert process is not None
        started = asyncio.get_running_loop().time()
        if shutdown == "cancel_during_scrape":
            token = CancellationToken()
            closing = asyncio.create_task(runtime.close(cancellation=token))
            await asyncio.sleep(.2)
            assert not closing.done()
            token.cancel("user_cancelled")
            await asyncio.wait_for(closing, 5)
        elif shutdown == "saturated":
            os.kill(process.pid, signal.SIGSTOP)
            try:
                while runtime.notify({"test": True}):
                    pass
                closing = asyncio.create_task(runtime.close())
                await asyncio.sleep(.1)
            finally:
                os.kill(process.pid, signal.SIGCONT)
            await closing
        else:
            await runtime.close()
        if shutdown != "cancel_during_scrape":
            assert asyncio.get_running_loop().time() - started >= 10
        assert process.returncode == 0
        assert not runtime.degraded
        assert runtime.summary is not None
        assert runtime.summary["complete"]
        assert runtime.summary["commit_revision"] == final_page.commit_revision
    finally:
        await runtime.close()
        await sink.close()


async def test_concurrent_replay_processes_cleanup_on_sigterm(tmp_path, stage_context):
    pytest.importorskip("opentelemetry.sdk")
    pytest.importorskip("prometheus_client")
    import sys

    directory = tmp_path / "targets"
    run = Run(name="replay")
    path = tmp_path / "run.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    await sink.finalize(run)
    await sink.close()
    processes = []

    async def start():
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "perf_benchmark.app.observe", str(path),
            "--settings", json.dumps(configuration(directory)),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        processes.append(process)
        assert process.stdout is not None
        async with asyncio.timeout(10):
            ready = json.loads(await process.stdout.readline())
        assert ready["status"] == "ready"
        assert ready["run_id"] == run.id
        return process, ready["port"]

    try:
        first, second = await asyncio.gather(start(), start())
        assert first[1] != second[1]
        files = list(directory.glob("*.benchmark.json"))
        assert len(files) == 2
        assert all(json.loads(path.read_text())[0]["labels"]["observer_replay"] == "1" for path in files)
        assert all(json.loads(path.read_text()) == [] for path in directory.glob("*.engines.json"))
        first[0].terminate()
        assert await asyncio.wait_for(first[0].wait(), 5) == 0
        assert len(list(directory.glob("*.benchmark.json"))) == 1
        assert second[0].returncode is None
    finally:
        for process in processes:
            if process.returncode is None:
                process.terminate()
        await asyncio.gather(*(asyncio.wait_for(process.wait(), 5) for process in processes))
    assert not list(directory.glob("*.json"))


async def test_replay_cancellation_joins_discovery_publication_before_cleanup(tmp_path, stage_context, monkeypatch):
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    from perf_benchmark.app.observe import serve
    from perf_benchmark.plugins.saver.sqlite.archive import exclusive_result, ResultBusyError

    directory = tmp_path / "targets"
    run = Run(name="replay-cancellation")
    path = tmp_path / "run.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    await sink.finalize(run)
    await sink.close()

    loop = asyncio.get_running_loop()
    started, published = asyncio.Event(), asyncio.Event()
    allow_publish = Event()
    publish, remove = DiscoveryRegistration.publish, DiscoveryRegistration.remove

    def delayed_publish(registration, groups):
        loop.call_soon_threadsafe(started.set)
        try:
            assert allow_publish.wait(5)
            publish(registration, groups)
        finally:
            loop.call_soon_threadsafe(published.set)

    def release_publish_after_remove(registration):
        remove(registration)
        allow_publish.set()

    monkeypatch.setattr(DiscoveryRegistration, "publish", delayed_publish)
    monkeypatch.setattr(DiscoveryRegistration, "remove", release_publish_after_remove)
    args = SimpleNamespace(database=path, saver_config=None, parent_pid=None, snapshot_socket=None,
                           control_fd=None, display_pid=None, registration_id=None)
    settings = ObservationSettings(discovery_dir=str(directory))
    observer = asyncio.create_task(serve(args, settings))
    try:
        await asyncio.wait_for(started.wait(), 5)
        # The page read has returned. Replay still owns its snapshot between reads.
        with pytest.raises(ResultBusyError, match="reader_active"), exclusive_result(path):
            pass
        observer.cancel()
        # SIGTERM cancels serve; a pending worker can complete after that signal.
        loop.call_later(.25, allow_publish.set)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(observer, 5)
        await asyncio.wait_for(published.wait(), 5)
        with exclusive_result(path):
            pass
        assert not list(directory.iterdir())
    finally:
        allow_publish.set()
        if not observer.done():
            observer.cancel()
            await asyncio.gather(observer, return_exceptions=True)


@pytest.mark.parametrize("fault", ["unlink_failure", "second_cancellation"])
async def test_snapshot_cleanup_still_cleans_discovery(tmp_path, stage_context, monkeypatch, caplog, fault):
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    from perf_benchmark.app.observe import serve

    directory = tmp_path / "targets"
    run = Run(name="snapshot-cleanup")
    path = tmp_path / "run.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    await sink.finalize(run)
    await sink.close()

    with TemporaryDirectory(prefix="pb-socket-") as socket_dir:
        snapshot_socket = Path(socket_dir) / "snapshot.sock"
        unlink = Path.unlink
        cleanup = web.AppRunner.cleanup
        entered, resume = asyncio.Event(), asyncio.Event()

        def deny_socket_unlink(path, *args, **kwargs):
            if path == snapshot_socket:
                raise PermissionError("fixture snapshot directory rejected unlink")
            return unlink(path, *args, **kwargs)

        async def pause_snapshot_cleanup(runner):
            entered.set()
            await resume.wait()
            await cleanup(runner)

        if fault == "unlink_failure":
            monkeypatch.setattr(Path, "unlink", deny_socket_unlink)
        else:
            monkeypatch.setattr(web.AppRunner, "cleanup", pause_snapshot_cleanup)
        args = SimpleNamespace(database=path, saver_config=None, parent_pid=os.getpid(), snapshot_socket=str(snapshot_socket),
                               control_fd=None, display_pid=None, registration_id=None)
        settings = ObservationSettings(discovery_dir=str(directory))
        observer = asyncio.create_task(serve(args, settings))
        try:
            async with asyncio.timeout(5):
                while not list(directory.glob("*.benchmark.json")):
                    await asyncio.sleep(.01)
            observer.cancel()
            if fault == "second_cancellation":
                await asyncio.wait_for(entered.wait(), 5)
                observer.cancel()
                resume.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(observer, 5)
            assert not list(directory.iterdir())
            assert "resource close failed" not in caplog.text
        finally:
            resume.set()
            if not observer.done():
                observer.cancel()
                await asyncio.gather(observer, return_exceptions=True)
