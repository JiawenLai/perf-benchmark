"""Build cancellation releases Cargo and its compiler descendants."""
import asyncio
import os
from pathlib import Path
import signal
import sys

import pytest

from perf_benchmark.plugins.executor import openai_chat
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.rust_executor import RustProcess


async def test_cancelled_build_stops_compiler_descendants(tmp_path, monkeypatch):
    marker = tmp_path / 'compiler-heartbeat'
    compiler = tmp_path / 'compiler.py'
    compiler.write_text(
        'import pathlib,time\n'
        f'p=pathlib.Path({str(marker)!r})\n'
        'while True:\n'
        ' p.write_text(str(time.monotonic_ns()))\n'
        ' time.sleep(.01)\n'
    )
    cargo = tmp_path / 'cargo'
    cargo.write_text(
        f'#!{sys.executable}\n'
        'import os,pathlib,subprocess,time\n'
        f'pathlib.Path({str(tmp_path / "pid")!r}).write_text(str(os.getpid()))\n'
        f'subprocess.Popen([{sys.executable!r},{str(compiler)!r}])\n'
        'time.sleep(60)\n'
    )
    cargo.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
    opening = asyncio.create_task(worker.open())
    try:
        async with asyncio.timeout(5):
            while not marker.exists():
                await asyncio.sleep(.01)
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        await asyncio.sleep(.1)
        stopped = marker.read_text()
        await asyncio.sleep(.1)
        assert marker.read_text() == stopped
        await worker.close()
        assert not Path(worker.directory.name).exists()
    finally:
        if not opening.done():
            opening.cancel()
            await asyncio.gather(opening, return_exceptions=True)
        pid_file = tmp_path / 'pid'
        if pid_file.exists():
            try:
                os.killpg(int(pid_file.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.parametrize('failure', ['missing_cargo', 'build_failure'])
async def test_build_failure_is_explicit_and_cleans_trial_directory(tmp_path, monkeypatch, failure):
    from perf_benchmark.runtime.rust_executor import RustWorkerError

    monkeypatch.setenv('PATH', str(tmp_path))
    if failure == 'build_failure':
        cargo = tmp_path / 'cargo'
        cargo.write_text(f'#!{sys.executable}\nimport sys\nsys.stderr.write("compiler failed")\nsys.exit(1)\n')
        cargo.chmod(0o755)
    worker = RustProcess(Path(openai_chat.__file__).with_name('rust'), CancellationToken())
    try:
        with pytest.raises((RuntimeError, RustWorkerError), match='required|build failed: compiler failed'):
            await worker.open()
        with pytest.raises(RuntimeError, match='exactly once'):
            await worker.open()
        with pytest.raises(RuntimeError, match='not open'):
            await worker.command({'kind': 'hello'})
    finally:
        await worker.close()
    assert worker.directory is None or not Path(worker.directory.name).exists()
