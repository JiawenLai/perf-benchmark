"""Managed Rust HTTP execution; the request host retains admission and prepared-body ownership."""
from __future__ import annotations

import asyncio
import hashlib
import os
import platform
import tomllib
from contextlib import AsyncExitStack, suppress
from dataclasses import asdict
from pathlib import Path
import shutil
import signal
import socket
import struct
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import orjson

from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.pipeline.measurement import ResponseTrace
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.runtime.http import PreparedBody
from perf_benchmark.runtime.http_executor import HttpExecutorRuntime


class RustWorkerError(RuntimeError):
    """An execution process failed; its outstanding Attempts cannot report success."""


async def _frame(reader):
    size = struct.unpack("!I", await reader.readexactly(4))[0]
    return orjson.loads(await reader.readexactly(size))


def _packet(value):
    encoded = orjson.dumps(value)
    return struct.pack("!I", len(encoded)) + encoded


class RustProcess:
    def __init__(self, package: Path, cancellation):
        self.package, self.cancellation = package, cancellation
        self.process = None
        self.reader = None
        self.control = None
        self.directory = None
        self.pending = {}
        self.starts = {}
        self.sequence = 0
        self.error = None
        self.send_lock = asyncio.Lock()
        self.control_lock = asyncio.Lock()
        self.close_task = None
        self.opened = False

    async def open(self):
        if self.opened or self.close_task is not None:
            raise RuntimeError("Rust runtime must be prepared exactly once")
        self.opened = True
        if sys.platform not in {"darwin", "linux"}:
            raise RuntimeError("Rust execution supports macOS and Linux monotonic clocks")
        compiler = shutil.which("cargo")
        if compiler is None:
            raise RuntimeError("Cargo and Rust 1.87.0 are required to build the execution worker")
        root = Path(__file__).resolve().parents[1]
        toolchain = tomllib.loads((root / "rust-toolchain.toml").read_text())["toolchain"]["channel"]
        identity = hashlib.sha256(f"{root}:{toolchain}:{platform.machine()}".encode()).hexdigest()[:20]
        cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "perf-benchmark" / "cargo" / identity
        cache.mkdir(parents=True, exist_ok=True)
        package_name = tomllib.loads((self.package / "Cargo.toml").read_text())["package"]["name"]
        self.directory = TemporaryDirectory(prefix="perf-rust-")
        binary = Path(self.directory.name) / "executor"
        build = await asyncio.create_subprocess_exec(
            compiler, "build", "--release", "--locked", "--manifest-path", str(root / "Cargo.toml"),
            "--package", package_name, "--target-dir", str(cache),
            cwd=root, start_new_session=True,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await build.communicate()
        except BaseException:
            with suppress(ProcessLookupError):
                os.killpg(build.pid, signal.SIGKILL)
            await finish_task(asyncio.create_task(build.wait()))
            raise
        if build.returncode:
            raise RustWorkerError("Rust worker build failed: " + stderr.decode(errors="replace"))
        await finish_task(asyncio.create_task(
            asyncio.to_thread(shutil.copy2, cache / "release" / package_name, binary)))
        self.control, child = socket.socketpair()
        self.control.setblocking(False)
        try:
            self.process = await asyncio.create_subprocess_exec(
                str(binary), str(child.fileno()), pass_fds=(child.fileno(),),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        finally:
            child.close()
        self.reader = asyncio.create_task(self._read())
        for _ in range(3):
            before = perf_counter_ns()
            hello = asyncio.create_task(self.command({"kind": "hello"}))
            try:
                value = await asyncio.wait_for(asyncio.shield(hello), 10)
            except BaseException:
                with suppress(ProcessLookupError):
                    self.process.kill()
                with suppress(Exception):
                    await finish_task(hello)
                raise
            after = perf_counter_ns()
            if not before <= value["now_ns"] <= after:
                raise RustWorkerError("Rust and Python do not share the same monotonic clock")

    def _fail(self, error):
        if self.error is None:
            self.error = RustWorkerError(f"execution worker failed: {type(error).__name__}")
            self.cancellation.cancel(str(self.error))
        for future in self.pending.values():
            if not future.done():
                future.set_exception(self.error)
                future.exception()
        self.pending.clear()
        self.starts.clear()

    async def _read(self):
        assert self.process is not None and self.process.stdout is not None
        reader = self.process.stdout
        try:
            while True:
                value = await _frame(reader)
                if value["kind"] == "started":
                    self.starts.pop(value["id"])(value["now_ns"])
                    continue
                self.starts.pop(value["id"], None)
                future = self.pending.pop(value["id"])
                if not future.done():
                    future.set_result(value)
        except asyncio.IncompleteReadError:
            if self.close_task is None or self.pending:
                self._fail(RustWorkerError("worker EOF"))
        except BaseException as exc:
            self._fail(exc)

    async def _control(self, value):
        assert self.control is not None
        async with self.control_lock:
            await asyncio.get_running_loop().sock_sendall(self.control, _packet(value))

    async def command(self, value, body=None, *, on_started=None):
        if self.process is None or self.close_task is not None:
            raise RuntimeError("Rust execution worker is not open")
        if self.error is not None:
            raise self.error
        assert self.process.stdin is not None
        writer = self.process.stdin
        self.sequence += 1
        token = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[token] = future
        if on_started is not None:
            self.starts[token] = on_started

        async def send():
            async with self.send_lock:
                if self.error is not None:
                    raise self.error
                writer.write(_packet({**value, "id": token}))
                await writer.drain()
                if body is not None:
                    # A bounded transport buffer copies each segment only as it drains.
                    for segment in body.segments:
                        view = memoryview(segment)
                        try:
                            for offset in range(0, len(view), 64 * 1024):
                                writer.write(view[offset:offset + 64 * 1024])
                                await writer.drain()
                        finally:
                            view.release()
        async def exchange():
            try:
                await send()
                return await asyncio.shield(future)
            except BaseException as exc:
                self._fail(exc)
                raise

        operation = asyncio.create_task(exchange())
        try:
            return await asyncio.shield(operation)
        except asyncio.CancelledError:
            async def cancel_and_settle():
                with suppress(ConnectionError, OSError):
                    await self._control({"kind": "cancel", "id": token})
                return await operation
            settlement = asyncio.create_task(cancel_and_settle())
            try:
                return await finish_task(settlement)
            except asyncio.CancelledError:
                return settlement.result()

    async def close(self):
        if self.close_task is None:
            self.close_task = asyncio.create_task(self._close())
        await finish_task(self.close_task)

    async def _close(self):
        try:
            if self.process is not None:
                with suppress(ConnectionError, OSError):
                    await self._control({"kind": "shutdown"})
                self.process.stdin.close()
                with suppress(ConnectionError):
                    await self.process.stdin.wait_closed()
                try:
                    await asyncio.wait_for(self.process.wait(), 10)
                except TimeoutError:
                    self.process.kill()
                    await self.process.wait()
                    self._fail(RustWorkerError("worker shutdown timed out"))
                if self.reader is not None:
                    await self.reader
                if self.process.returncode:
                    self._fail(RustWorkerError("worker exited unsuccessfully"))
            if self.error is not None:
                raise self.error
        finally:
            if self.control is not None:
                self.control.close()
            if self.directory is not None:
                self.directory.cleanup()


class RustHttpExecutorRuntime(HttpExecutorRuntime):
    def __init__(self, plugin, settings, cancellation, package: Path):
        super().__init__(plugin, settings, cancellation)
        self.worker = RustProcess(package, cancellation)

    async def prepare(self):
        await self.worker.open()

    def _create_response_decoder(self, spec):
        return None  # Response decoding is owned by the execution process.

    async def execute_attempt(self, prepared, signal):
        if not isinstance(prepared.body, PreparedBody):
            raise TypeError("Rust HTTP execution requires a segmented PreparedBody")
        task = asyncio.current_task()
        assert task is not None
        signal.bind(task.cancel)
        try:
            spec = prepared.spec
            value = await self.worker.command({
                "kind": "request", "url": spec.url, "method": spec.method,
                "notify_start": signal.started_callback is not None,
                "expectations": spec.response_expectations,
                "headers": {"Content-Type": prepared.body.content_type, **spec.headers},
                "body_length": prepared.body.content_length, "stream": spec.streaming,
                "retain": spec.retain_output, "timeout": self.settings.get("timeout_seconds", 300),
                "plan": asdict(signal.plan),
                "session_id": prepared.input.session.id,
                "connection_scope": self.settings.get("connection_scope", "session"),
                "verify_ssl": self.settings.get("verify_ssl", False),
            }, prepared.body, on_started=signal.started_callback)
            result = AttemptResult(prepared.input.turn.id, prepared.input.attempt,
                                   request_facts=prepared.request_facts)
            result.status = value["status"]
            result.error, result.error_origin = value.get("error"), value.get("error_origin")
            result.retryable = value["retryable"]
            result.usage = value["usage"]
            result.continuation_valid = value["continuation_valid"]
            continuation = value["continuation"]
            result.continuation_payload = orjson.dumps(continuation) if continuation is not None else None
            result.trace = ResponseTrace(result.turn_id, tuple(tuple(row) for row in value["samples"]), result.attempt)
            for key in ("trigger_ns", "decision_ns", "applied_ns"):
                setattr(result, key, value[key])
            request = result.request
            request.attempts, request.response_mode = result.attempt, "stream" if spec.streaming else "non_stream"
            request.started_ns, request.response_completed_ns = value["started_ns"], value["completed_ns"]
            request.http_status, request.output_chars = value["http_status"], value["output_chars"]
            request.finish_reason = value.get("finish_reason")
            request.output_kind = value["output_kind"]
            if result.trace.samples:
                request.first_output_ns, request.last_output_ns = result.trace.samples[0][1], result.trace.samples[-1][1]
                request.output_event_count = len(result.trace.samples)
            if result.error_origin == "client" and signal.reason is not None:
                result.error, result.error_origin = signal.reason, signal.origin
                result.trigger_ns, result.decision_ns = signal.trigger_ns, signal.decision_ns
                result.status = "failed" if signal.action == "fail" else "cancelled"
                result.retryable = signal.action == "fail" and result.recoverable
            return result
        finally:
            signal.close()
            await self.release(prepared)

    async def close_session(self, session_id: str):
        if self.settings.get("connection_scope", "session") == "session":
            await self.worker.command({"kind": "close_session", "session_id": session_id})

    async def _close(self):
        async with AsyncExitStack() as scope:
            own(scope, self.worker.close)
            await super()._close()
