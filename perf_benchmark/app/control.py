"""Bounded local child-process handles; SQLite remains the result authority."""
import asyncio
import builtins
import os
from pathlib import Path
import re
import signal
import sqlite3
import sys
import tempfile
from uuid import uuid4

import orjson
from aiohttp import web


CONTROL = web.AppKey("control", object)
_DIAGNOSTIC_LINE_BYTES = 8192
_DIAGNOSTIC_TAIL_BYTES = 4096
_DIAGNOSTIC_FILE_BYTES = 1024 * 1024
_DIAGNOSTIC_DIRECTORY_BYTES = 64 * 1024 * 1024
_DIAGNOSTIC_DIRECTORY_FILES = 512
_DIAGNOSTIC_POLL_SECONDS = 1.0
_DIAGNOSTIC_DRAIN_SECONDS = 1.0
_DIAGNOSTIC_LIMIT = b"[diagnostic log limit reached; remaining output omitted]\n"
_SOURCE_ROOT = Path(__file__).resolve().parents[1]
_STACK_FRAME = re.compile(r'^  File "([^"\r\n]+)", line ([0-9]{1,9})(?:, in [^\r\n]+)?$')
_LOG_RECORD = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) (DEBUG|INFO|WARNING|ERROR|CRITICAL) ([A-Za-z_][A-Za-z_0-9.]*) .*$")
_EXCEPTION_TYPES = frozenset(name for name, value in vars(builtins).items()
                             if isinstance(value, type) and issubclass(value, BaseException)) | {
                                 "PipelineError", "PluginNotFound", "HookNotFound", "ResultArchiveError"}
_LOGGER_ALIASES = frozenset(("perf_benchmark", "perf_benchmark.coordinator", "perf_benchmark.metrics",
                             "perf_benchmark.metrics.standard", "perf_benchmark.prefix_cache", "datasets", "transformers"))


def _open_job_log(root, identifier, active=()):
    directory = root / "logs"
    directory.mkdir(mode=0o700, exist_ok=True)
    if not directory.resolve().is_relative_to(root):
        raise OSError("diagnostic directory must stay inside result root")
    sizes = {}
    for entry in directory.iterdir():
        if entry.is_symlink() or not entry.is_file():
            raise ValueError("diagnostic directory contains an unsupported entry")
        sizes[str(entry)] = entry.stat().st_size
    reserved = sum(max(0, _DIAGNOSTIC_FILE_BYTES - sizes.get(path, 0)) for path in active)
    if (len(sizes) >= _DIAGNOSTIC_DIRECTORY_FILES
            or sum(sizes.values()) + reserved + _DIAGNOSTIC_FILE_BYTES > _DIAGNOSTIC_DIRECTORY_BYTES):
        # Unknown and active history is never deleted to admit another job.
        raise ValueError("diagnostic storage budget exhausted; preserve active logs and free confirmed inactive history")
    path = directory / (identifier + ".log")
    return path, os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def _safe_diagnostic_line(raw):
    text = raw.removesuffix(b"\r").decode("utf-8", errors="replace")
    if text == "Traceback (most recent call last):":
        return b"Traceback (most recent call last):\n", False
    if frame := _STACK_FRAME.fullmatch(text):
        try:
            path = Path(frame[1]).resolve()
            if path.is_relative_to(_SOURCE_ROOT) and path.suffix == ".py" and path.is_file():
                return f'  File "perf_benchmark/{path.relative_to(_SOURCE_ROOT).as_posix()}", line {frame[2]}\n'.encode(), False
        except (OSError, ValueError, RuntimeError):
            pass
        return b"[external stack frame]\n", True
    if record := _LOG_RECORD.fullmatch(text):
        name = record[3]
        try:
            module = _SOURCE_ROOT.parent / name.replace(".", "/")
            known = name in _LOGGER_ALIASES or (name.startswith("perf_benchmark.") and
                    (module.with_suffix(".py").is_file() or (module / "__init__.py").is_file()))
        except (OSError, ValueError, RuntimeError):
            known = False
        name = name if known else "[logger omitted]"
        return f"{record[1]} {record[2]} {name} [message omitted]\n".encode(), True
    exception = text.split(":", 1)[0].rsplit(".", 1)[-1]
    if exception in _EXCEPTION_TYPES:
        return f"{exception}: [message omitted]\n".encode(), True
    # No source values, arbitrary stdout, exception messages or continuation
    # lines are persisted. New formats require an explicit safe projection.
    return b"[unstructured diagnostic omitted]\n", bool(text)


def _write_diagnostics(stream, output):
    stream.write(output)
    stream.flush()


def _discard_unowned_job_log(log, stream):
    try:
        stream.close()
    finally:
        log.unlink(missing_ok=True)


async def _append_diagnostics(job, stream, output):
    if not output or job["diagnostic_state"] == "failed" or job["diagnostic_truncated"]:
        return
    available = _DIAGNOSTIC_FILE_BYTES - len(_DIAGNOSTIC_LIMIT) - job["diagnostic_bytes"]
    if len(output) > available:
        output = output[:available] + _DIAGNOSTIC_LIMIT
        job["diagnostic_truncated"] = True
    try:
        await asyncio.to_thread(_write_diagnostics, stream, output)
        job["diagnostic_bytes"] += len(output)
    except OSError as exc:
        # Still drain after disk failure; diagnostics cannot block cleanup.
        job.update(diagnostic_state="failed", diagnostic_error=type(exc).__name__)


async def _capture_diagnostics(job, stream):
    buffer, oversized = b"", False
    loop, deadline = asyncio.get_running_loop(), None
    try:
        while True:
            if job["process"].returncode is not None and deadline is None:
                deadline = loop.time() + _DIAGNOSTIC_DRAIN_SECONDS
            remaining = _DIAGNOSTIC_POLL_SECONDS if deadline is None else deadline - loop.time()
            if remaining <= 0:
                if job["diagnostic_state"] != "failed":
                    job.update(diagnostic_state="failed", diagnostic_error="DiagnosticDrainTimeout")
                # Process has no public close-stdout API. Close only our read
                # transport after this child exits, never signal descendants.
                job["process"].stdout._transport.close()
                break
            try:
                chunk = await asyncio.wait_for(
                    job["process"].stdout.read(_DIAGNOSTIC_LINE_BYTES),
                    min(_DIAGNOSTIC_POLL_SECONDS, remaining),
                )
            except TimeoutError:
                continue
            if not chunk:
                break
            buffer += chunk
            output = bytearray()
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if not oversized:
                    if job["diagnostic_truncated"] or job["diagnostic_state"] == "failed":
                        job["diagnostic_omitted_lines"] += 1
                        continue
                    if len(line) > _DIAGNOSTIC_LINE_BYTES:
                        safe, omitted = b"[oversized diagnostic line omitted]\n", True
                    else:
                        safe, omitted = _safe_diagnostic_line(line)
                    output.extend(safe)
                    job["diagnostic_omitted_lines"] += omitted
                oversized = False
            if len(buffer) > _DIAGNOSTIC_LINE_BYTES:
                if not oversized:
                    output.extend(b"[oversized diagnostic line omitted]\n")
                    job["diagnostic_omitted_lines"] += 1
                buffer, oversized = b"", True
            await _append_diagnostics(job, stream, output)
        if buffer and not oversized and job["diagnostic_state"] != "failed":
            safe, omitted = _safe_diagnostic_line(buffer)
            job["diagnostic_omitted_lines"] += omitted
            await _append_diagnostics(job, stream, safe)
    except (OSError, ValueError) as exc:
        job.update(diagnostic_state="failed", diagnostic_error=type(exc).__name__)
    finally:
        try:
            await asyncio.to_thread(stream.close)
        except OSError as exc:
            job.update(diagnostic_state="failed", diagnostic_error=type(exc).__name__)
        if job["diagnostic_state"] != "failed":
            job["diagnostic_state"] = "truncated" if job["diagnostic_truncated"] else "complete"


def require_directory(path, label):
    try:
        resolved = Path(path).resolve(strict=True)
    except FileNotFoundError:
        raise ValueError(f"{label} does not exist") from None
    if not resolved.is_dir():
        raise ValueError(f"{label} is not a directory")
    return resolved


def require_writable(root):
    probe = Path(root) / (".perf-benchmark-write-" + uuid4().hex)
    try:
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError:
        raise ValueError("result root is not writable") from None
    try:
        os.close(fd)
    finally:
        try:
            os.unlink(probe)
        except OSError:
            pass


class RunControl:
    def __init__(self, config_root, result_root, limit=8):
        self.config_root = require_directory(config_root, "config root")
        self.result_root = require_directory(result_root, "result root")
        self.limit, self.jobs = limit, {}
        self.lock = asyncio.Lock()

    def configs(self):
        try:
            paths = [path for path in self.config_root.rglob("*")
                     if path.suffix in {".yaml", ".yml"} and path.is_file()
                     and path.resolve().is_relative_to(self.config_root)]
        except OSError:
            raise ValueError("config root is not readable") from None
        return sorted(str(path.relative_to(self.config_root)) for path in paths)

    def config_path(self, name):
        try:
            path = (self.config_root / name).resolve(strict=True)
        except FileNotFoundError:
            raise ValueError("select an existing YAML inside config root") from None
        if (not path.is_file() or not path.is_relative_to(self.config_root)
                or path.suffix not in {".yaml", ".yml"}):
            raise ValueError("select an existing YAML inside config root")
        return path

    def upload(self, name, content):
        from .config import load_config
        from .control_config import config_summary
        from perf_benchmark.plugins import create_registry

        if (not isinstance(name, str) or not name or len(name) > 160
                or Path(name).name != name or any(c in name for c in ('/', '\\', '\x00'))
                or name.startswith('.') or Path(name).suffix not in {'.yaml', '.yml'}
                or not isinstance(content, str) or not content.strip()
                or len(content.encode('utf-8')) > 262144):
            raise ValueError('upload requires a YAML filename and nonempty content up to 256 KB')
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.config_root,
                                             prefix='.upload-', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            try:
                config, _ = load_config(temporary)
                create_registry().bind_pipeline(config.get('pipeline', {}))
                config_summary(temporary)
            except Exception:
                # Validators may include arbitrary source values, including secrets.
                raise ValueError('场景校验失败：请检查 YAML 结构、插件名称及其设置。') from None
            try:
                # Atomic, no overwrite; the temporary file already has mode 0600.
                os.link(temporary, self.config_root / name)
            except FileExistsError:
                raise web.HTTPConflict(text='同名场景已存在，请重命名文件后上传。') from None
            return name
        except OSError:
            raise ValueError('无法保存场景，请检查服务端场景目录权限。') from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    async def start(self, name):
        path = self.config_path(name)
        require_writable(self.result_root)
        async with self.lock:
            while len(self.jobs) >= self.limit:
                completed = next((key for key, value in self.jobs.items() if value["process"].returncode is not None), None)
                if completed is None:
                    raise web.HTTPTooManyRequests(text="local running process limit reached")
                await asyncio.shield(self.jobs[completed]["capture"])
                self.jobs.pop(completed)
            identifier = uuid4().hex
            database = self.result_root / (identifier + ".sqlite")
            active = tuple(value["log"] for value in self.jobs.values() if value["diagnostic_state"] == "capturing")
            loop = asyncio.get_running_loop()
            opening = loop.run_in_executor(None, _open_job_log, self.result_root, identifier, active)
            log = stream = None
            transferred = cancelled = False
            try:
                while True:
                    try:
                        log, stream = await asyncio.shield(opening)
                        break
                    except asyncio.CancelledError:
                        # Repeated cancellation must not cancel the executor
                        # Future or lose the worker's eventual opened stream.
                        cancelled = True
                    except OSError:
                        raise ValueError("cannot create process diagnostics") from None
                if cancelled:
                    raise asyncio.CancelledError
                try:
                    process = await asyncio.create_subprocess_exec(
                        sys.executable, "-m", "perf_benchmark", "run", str(path),
                        "--output-database", str(database), stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT)
                except OSError:
                    raise ValueError("cannot execute perf-benchmark CLI") from None
                job = {"process": process, "config": name, "sqlite": str(database), "log": str(log),
                       "diagnostic_state": "capturing", "diagnostic_error": None, "diagnostic_bytes": 0,
                       "diagnostic_truncated": False, "diagnostic_omitted_lines": 0}
                job["capture"] = asyncio.create_task(_capture_diagnostics(job, stream))
                self.jobs[identifier] = job
                transferred = True
                return identifier
            finally:
                try:
                    if stream is not None and not transferred:
                        cleanup = loop.run_in_executor(None, _discard_unowned_job_log, log, stream)
                        while True:
                            try:
                                await asyncio.shield(cleanup)
                                break
                            except asyncio.CancelledError:
                                cancelled = True
                finally:
                    if cancelled:
                        raise asyncio.CancelledError

    def status(self):
        return [{"id": key, "config": value["config"], "sqlite": value["sqlite"],
                 "process_state": "running" if value["process"].returncode is None else "exited",
                 "exit_code": value["process"].returncode} for key, value in self.jobs.items()]

    def diagnostics(self, job):
        result = {"state": job["diagnostic_state"], "file": job["log"],
                  "error": job["diagnostic_error"], "tail": "", "content_policy": "structure_only",
                  "log_truncated": job["diagnostic_truncated"], "omitted_lines": job["diagnostic_omitted_lines"]}
        try:
            with open(job["log"], "rb") as stream:
                stream.seek(0, os.SEEK_END)
                size = stream.tell()
                stream.seek(max(0, size - _DIAGNOSTIC_TAIL_BYTES))
                result["tail"] = stream.read(_DIAGNOSTIC_TAIL_BYTES).decode("utf-8", errors="ignore")
                result["tail_truncated"] = size > _DIAGNOSTIC_TAIL_BYTES
        except OSError as exc:
            result.update(state="failed", error=type(exc).__name__)
        return result

    async def cancel(self, identifier):
        async with self.lock:
            value = self.jobs.get(identifier)
            if value is None:
                raise web.HTTPNotFound(text="process handle not owned by this service")
            if value["process"].returncode is None:
                try:
                    value["process"].send_signal(signal.SIGINT)
                except ProcessLookupError:
                    pass

    async def close(self):
        for identifier in tuple(self.jobs):
            await self.cancel(identifier)
        # Await reliable writer cleanup. There is no forced kill or stale-PID adoption.
        await asyncio.gather(*(value["process"].wait() for value in self.jobs.values()))
        await asyncio.gather(*(asyncio.shield(value["capture"]) for value in self.jobs.values()))
        self.jobs.clear()


def same_origin(request):
    origin = request.headers.get("Origin")
    if origin is not None and origin != f"{request.scheme}://{request.host}":
        raise web.HTTPForbidden(text="cross-origin control is not permitted")
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()


async def endpoint(request):
    control = request.app[CONTROL]
    action = request.match_info["action"]
    if request.method == "GET":
        if action == "config":
            from .control_config import config_summary

            if set(request.query) != {"name"} or not request.query["name"]:
                raise ValueError("config summary requires config filename")
            def preview():
                return {"config": request.query["name"], **config_summary(control.config_path(request.query["name"]))}
            value = await asyncio.to_thread(preview)
        else:
            value = {"configs": await asyncio.to_thread(control.configs)} if action == "configs" else {"jobs": control.status()}
        if action == "jobs":
            from .results.service import SERVICE
            service = request.app[SERVICE]
            handles = control.jobs.copy()
            for job in value["jobs"]:
                handle = handles[job["id"]]
                if job["process_state"] == "exited":
                    await asyncio.shield(handle["capture"])
                job["diagnostics"] = await service.read(lambda handle=handle: control.diagnostics(handle))
                def identity(path=job["sqlite"]):
                    try:
                        reader = service.catalog.plugin.open_reader(path)
                        ids = reader.run_ids()
                        # Publish a link only after its identity is discoverable
                        # by the results API, including within the catalog TTL.
                        if len(ids) == 1 and ids[0] not in service.catalog.locations:
                            service.catalog.refresh(force=True)
                        if len(ids) == 1 and ids[0] not in service.catalog.locations:
                            return None
                        return ids[0] if len(ids) == 1 else None
                    except (OSError, ValueError, RuntimeError, sqlite3.Error):
                        return None  # Saver has not published a readable identity yet.
                job["run_id"] = await service.read(identity)
    else:
        same_origin(request)
        if action == "upload":
            request = request.clone(client_max_size=2 * 1024 * 1024)
        value = await request.json()
        if action == "upload":
            if not isinstance(value, dict) or set(value) != {"name", "content"}:
                raise ValueError("upload requires name and content")
            name = await asyncio.to_thread(control.upload, value["name"], value["content"])
            value = {"config": name}
        elif action == "start":
            if not isinstance(value, dict) or set(value) != {"config"} or not isinstance(value["config"], str):
                raise ValueError("start requires config filename")
            value = {"id": await control.start(value["config"])}
        else:
            if not isinstance(value, dict) or set(value) != {"id"}:
                raise ValueError("cancel requires process handle id")
            await control.cancel(value["id"])
            value = {"cancel_requested": True}
    return web.Response(body=orjson.dumps(value), content_type="application/json")


def add_routes(app, config_root, result_root):
    app[CONTROL] = RunControl(config_root, result_root)
    app.router.add_get("/api/control/{action:configs|config|jobs}", endpoint)
    app.router.add_post("/api/control/{action:start|cancel|upload}", endpoint)
    async def cleanup(app):
        await app[CONTROL].close()
    app.on_cleanup.append(cleanup)
