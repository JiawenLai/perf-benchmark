"""Bounded local child-process handles; SQLite remains the result authority."""
import asyncio
import os
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
from uuid import uuid4

import orjson
from aiohttp import web


CONTROL = web.AppKey("control", object)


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
                self.jobs.pop(completed)
            identifier = uuid4().hex
            database = self.result_root / (identifier + ".sqlite")
            try:
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "perf_benchmark", "run", str(path),
                    "--output-database", str(database), stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL)
            except OSError:
                raise ValueError("cannot execute perf-benchmark CLI") from None
            self.jobs[identifier] = {"process": process, "config": name, "sqlite": str(database)}
            return identifier

    def status(self):
        return [{"id": key, "config": value["config"], "sqlite": value["sqlite"],
                 "process_state": "running" if value["process"].returncode is None else "exited",
                 "exit_code": value["process"].returncode} for key, value in self.jobs.items()]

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
            for job in value["jobs"]:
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
