"""The Rich process is detachable and cannot affect the benchmark's result path."""

import asyncio
import os
from pathlib import Path
import pty
import signal
import sys
import termios
from types import SimpleNamespace

import pytest

from perf_benchmark.app import main
from perf_benchmark.app.live_tui import LiveDisplay, render
from perf_benchmark.runtime.observation import ObservationRuntime


ROOT = Path(__file__).resolve().parents[2]


def _consume_pty_output(master):
    """A terminal consumes display output while accepting keys and signals."""
    loop = asyncio.get_running_loop()
    os.set_blocking(master, False)

    def read_output():
        try:
            while os.read(master, 65536):
                pass
        except BlockingIOError:
            return
        except OSError:
            pass  # PTYs report EIO when the slave closes.
        loop.remove_reader(master)

    loop.add_reader(master, read_output)
    return lambda: loop.remove_reader(master)


async def test_tui_rejects_non_terminal_before_run(monkeypatch):
    monkeypatch.setattr(main.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with pytest.raises(ValueError, match="interactive terminal"):
        await main.run_config(ROOT / "examples/openqa-ollama.yaml", tui=True)


async def test_tui_rejects_missing_observation_dependency_before_run(monkeypatch):
    monkeypatch.setattr(main.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(main.sys, "stdout", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(ObservationRuntime, "validate", lambda *_: (_ for _ in ()).throw(ValueError("missing SDK")))
    with pytest.raises(ValueError, match="missing SDK"):
        await main.run_config(ROOT / "examples/openqa-ollama.yaml", tui=True)


@pytest.mark.parametrize("close_with", ["q", "signal"])
async def test_display_process_detaches_or_handles_signal(close_with):
    master, slave = pty.openpty()
    stop_reading = _consume_pty_output(master)
    process = None
    previous = termios.tcgetattr(slave)
    ready_read, ready_write = os.pipe()
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "perf_benchmark.app.live_tui", "--child", "/tmp/no-observer.sock",
            "--ready-fd", str(ready_write), pass_fds=(ready_write,),
            stdin=slave, stdout=slave, stderr=slave,
        )
        async with asyncio.timeout(5):
            assert await asyncio.to_thread(os.read, ready_read, 1) == b"1"
        if close_with == "q":
            os.write(master, b"dgq")
        else:
            process.send_signal(signal.SIGINT)
        async with asyncio.timeout(4):
            assert await process.wait() == 0
        restored = termios.tcgetattr(slave)
        # macOS can change EXTPROC on PTY attachment; verify the modes we own.
        mask = termios.ECHO | termios.ICANON | termios.ISIG | termios.IEXTEN
        assert restored[3] & mask == previous[3] & mask
        assert restored[6][termios.VMIN] == previous[6][termios.VMIN]
        assert restored[6][termios.VTIME] == previous[6][termios.VTIME]
    finally:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        stop_reading()
        os.close(ready_read)
        os.close(ready_write)
        os.close(master)
        os.close(slave)


async def test_live_display_waits_for_child_ready_and_cleans_socket_directory(monkeypatch):
    master, slave = pty.openpty()
    stop_reading = _consume_pty_output(master)
    spawn = asyncio.create_subprocess_exec

    async def on_pty(*args, **kwargs):
        return await spawn(*args, stdin=slave, stdout=slave, stderr=slave, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", on_pty)
    display = LiveDisplay("http://127.0.0.1:9090")
    try:
        await display.start()
        assert display.process is not None and display.process.returncode is None
        directory = Path(display.directory.name)
        await display.stop()
        assert not directory.exists()
    finally:
        await display.stop()
        stop_reading()
        os.close(master)
        os.close(slave)


def test_live_display_validates_prometheus_endpoint():
    with pytest.raises(ValueError, match="prometheus-url"):
        LiveDisplay("http://user:secret@127.0.0.1:9090")


def test_live_view_labels_committed_read_coverage_and_drops():
    from rich.console import Console
    snapshot = {"run_id": "run", "run_status": "running", "revision": 75, "pending_commits": 25,
        "updated_at": None, "load_at": None, "trials": {}, "counts": {},
        "load": {}, "resources": {}, "writers": {}, "preview": {}, "final_metrics": {},
        "gpu": {"state": "not_configured", "devices": []}, "notifications_dropped": 2}
    console = Console(record=True, width=120)
    console.print(render(snapshot, show_gpu=False))
    output = console.export_text()
    assert "提交修订号 75 · 修订号差 25" in output
    assert "通知丢弃 2" in output


@pytest.mark.parametrize("shared_gpu", [False, True])
def test_live_view_shows_resource_coverage_and_gpu_source_without_stale_values(monkeypatch, shared_gpu):
    from rich.console import Console
    import perf_benchmark.app.live_tui as module
    import perf_benchmark.integrations.observation_export as export_module
    from perf_benchmark.integrations.observation_export import LiveSnapshot

    monkeypatch.setattr(module.time, "time", lambda: 2000)
    monkeypatch.setattr(export_module, "time", lambda: 2000)
    snapshot = LiveSnapshot()
    snapshot.resource_sample({"sample_started_at_ms": 1_999_000, "sample_finished_at_ms": 1_999_100,
        "groups": {"workers": {"membership": "known", "expected_processes": 3, "metrics": {
            "cpu_percent": {"value": None, "availability": "unavailable", "reasons": ["initial_sample"], "observed_processes": 2},
            "rss_bytes": {"value": None, "availability": "unavailable", "reasons": ["access_denied"], "observed_processes": 2}}}}})
    fields = {
        "utilization": {"value": 11, "sample_at_ms": 1_999_000, "sample_time_basis": "prometheus_sample",
                        "availability": "available", "reason": None},
        "memory_mib": {"value": 98765, "sample_at_ms": 1_980_000, "sample_time_basis": "prometheus_sample",
                       "availability": "stale", "reason": "stale_sample"},
        "power_watts": {"value": None, "sample_at_ms": None, "sample_time_basis": "prometheus_sample",
                        "availability": "unknown", "reason": "missing_sample_time"},
    }
    snapshot.gpu = {"state": "available", "devices": [{"instance": host, "gpu": "0", "uuid": None, "fields": fields}
                                                       for host in ("a:9400", "b:9400")]}
    if shared_gpu:
        snapshot.gpu["scope"] = "shared_device"
        for index, device in enumerate(snapshot.gpu["devices"]):
            device["gpu_target_id"] = f"lab-{index}"
    console = Console(record=True, width=200)
    cached = snapshot.view()
    console.print(render(cached, show_gpu=True))
    output = console.export_text()
    assert "已采样 2/3 个进程" in output and "CPU 首次采样" in output and "无读取权限" in output
    assert "a:9400 · GPU 0" in output and "b:9400 · GPU 0" in output
    assert "11 · 1s 前" in output
    assert "来源时间未知" in output and "过期 20s" in output
    assert "98765" not in output
    assert "部分字段可用" in output
    if shared_gpu:
        assert "共享设备实时活动" in output
        assert "lab-0 · a:9400 · GPU 0" in output
    monkeypatch.setattr(module.time, "time", lambda: 2016)
    console.print(render(cached, show_gpu=True))
    expired = console.export_text()
    assert " · stale" in expired
    assert " · available" not in expired
    assert "过期 17s" in expired and "11 ·" not in expired

    monkeypatch.setattr(module.time, "time", lambda: 2000)
    console.print(render(cached, show_gpu=True, observer_connected=False))
    disconnected = console.export_text()
    assert "Observer 连接中断" in disconnected
    assert "最后快照 · 部分字段可用" in disconnected
    assert " · available" not in disconnected


def test_live_view_uses_sampling_start_for_resource_freshness(monkeypatch):
    from rich.console import Console
    import perf_benchmark.app.live_tui as module
    import perf_benchmark.integrations.observation_export as export_module
    from perf_benchmark.integrations.observation_export import LiveSnapshot

    monkeypatch.setattr(module.time, "time", lambda: 2000)
    monkeypatch.setattr(export_module, "time", lambda: 2000)
    snapshot = LiveSnapshot()
    snapshot.resource_sample({"sample_started_at_ms": 1_990_000, "sample_finished_at_ms": 2_000_000,
        "groups": {"benchmark": {"membership": "known", "expected_processes": 1, "metrics": {
            name: {"value": value, "availability": "available", "reasons": [], "observed_processes": 1}
            for name, value in (("cpu_percent", 9876), ("rss_bytes", 8192))}}}})
    console = Console(record=True, width=160)
    console.print(render(snapshot.view(), show_gpu=False))
    output = console.export_text()
    assert "样本过期" in output
    assert "9876" not in output and "0.0 MiB" not in output


async def test_tui_cleanup_failure_does_not_change_run_result(monkeypatch, capsys):
    import perf_benchmark.app.live_tui as module

    stdout = sys.stdout
    monkeypatch.setattr(main.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(main.sys, "stdout", SimpleNamespace(isatty=lambda: True, write=stdout.write,
                                                           flush=stdout.flush))
    monkeypatch.setattr(ObservationRuntime, "validate", lambda *_: None)

    class Display:
        prometheus_url = "http://127.0.0.1:9090"
        socket_path = "/tmp/example.sock"
        process = SimpleNamespace(pid=123)

        def __init__(self, url):
            assert url == self.prometheus_url

        async def start(self):
            pass

        async def stop(self):
            raise RuntimeError("display exited")

    async def execute(config, base_dir, live_display, *, run_id):
        assert run_id is None
        assert config["observation"]["enabled"] is True
        assert live_display is not None
        return SimpleNamespace(id="run", status="succeeded", metrics={}, artifacts={})

    monkeypatch.setattr(module, "LiveDisplay", Display)
    monkeypatch.setattr(main, "execute_config", execute)
    assert await main.run_config(ROOT / "examples/openqa-ollama.yaml", tui=True) == 0
    assert "display exited" in capsys.readouterr().err
