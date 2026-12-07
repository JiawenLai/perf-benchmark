"""Bounded local child-process handles; SQLite remains the result authority."""
import asyncio
import hashlib
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import secrets
import signal
import sys
import tempfile
from urllib.parse import quote
from uuid import uuid4

import orjson
from aiohttp import web
from filelock import AsyncFileLock, FileLock, Timeout

from . import task_records, task_stop, workbench_assets, workbench_presets
from .launch_record import FORM_CREDENTIAL_NAMES_ENV, owner_digest, replay_cookie_name
from .redaction import DIAGNOSTIC_CAUSES, DIAGNOSTIC_EXCEPTION_TYPES, diagnostic_cause
from .workbench_dataset_catalog import DatasetCatalog


CONTROL = web.AppKey("control", object)
_DIAGNOSTIC_LINE_BYTES = 8192
_DIAGNOSTIC_FILE_BYTES = 1024 * 1024
_DIAGNOSTIC_DIRECTORY_BYTES = 64 * 1024 * 1024
_DIAGNOSTIC_DIRECTORY_FILES = 512
_DIAGNOSTIC_POLL_SECONDS = 1.0
_DIAGNOSTIC_DRAIN_SECONDS = 1.0
_DIAGNOSTIC_LIMIT = b"[diagnostic log limit reached; remaining output omitted]\n"
_SOURCE_ROOT = Path(__file__).resolve().parents[1]
_STACK_FRAME = re.compile(r'^  File "([^"\r\n]+)", line ([0-9]{1,9})(?:, in [^\r\n]+)?$')
_LOG_RECORD = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) (DEBUG|INFO|WARNING|ERROR|CRITICAL) ([A-Za-z_][A-Za-z_0-9.]*) .*$")
_LOGGER_ALIASES = frozenset(("perf_benchmark", "perf_benchmark.coordinator", "perf_benchmark.metrics",
                             "perf_benchmark.metrics.standard", "perf_benchmark.prefix_cache", "datasets", "transformers"))


def _open_job_log(root, identifier, active=()):
    directory = root / "runs"
    sizes = {}
    for entry in directory.glob("run-*/task.log"):
        if entry.parent.is_symlink():
            raise ValueError("diagnostic directory contains an unsupported entry")
        if entry.is_symlink() or not entry.is_file():
            raise ValueError("diagnostic directory contains an unsupported entry")
        sizes[str(entry)] = entry.stat().st_size
    reserved = sum(max(0, _DIAGNOSTIC_FILE_BYTES - sizes.get(path, 0)) for path in active)
    if (len(sizes) >= _DIAGNOSTIC_DIRECTORY_FILES
            or sum(sizes.values()) + reserved + _DIAGNOSTIC_FILE_BYTES > _DIAGNOSTIC_DIRECTORY_BYTES):
        # Unknown and active history is never deleted to admit another job.
        raise ValueError("diagnostic storage budget exhausted; preserve active logs and free confirmed inactive history")
    path = directory / identifier / "task.log"
    return path, os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def _diagnostic_exception(text, job):
    kind, _, message = text.partition(":")
    exception = kind.rsplit(".", 1)[-1]
    if exception in DIAGNOSTIC_EXCEPTION_TYPES:
        cause = diagnostic_cause(exception, message.strip())
        if job is not None:
            job.update(diagnostic_exception=exception, diagnostic_cause=cause)
        return exception, cause
    return None


def _safe_diagnostic_line(raw, job=None):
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
    if diagnostic := _diagnostic_exception(text, job):
        exception, cause = diagnostic
        message = DIAGNOSTIC_CAUSES.get(cause, "[message omitted]")
        return f"{exception}: {message}\n".encode(), True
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


def _final_record(job, status, **extra):
    record = {**job["record"], "status": status, **extra}
    if status in {"succeeded", "failed", "cancelled"}:
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
    task_records.write_record(Path(job["log"]).parent, record)
    job["record"] = record


async def _watch_task(job, stream, snapshot, lease, on_finished):
    try:
        try:
            try:
                await asyncio.to_thread(_final_record, job, "running")
            except OSError:
                logging.getLogger(__name__).exception("Could not update running task registration")
            await _capture_diagnostics(job, stream)
        finally:
            await job["process"].wait()
        code = job["process"].returncode
        status = "cancelled" if task_records.stop_requested(Path(job["log"]).parent) else "succeeded" if code == 0 else "failed"
        extra = ({key: job[key] for key in ("diagnostic_exception", "diagnostic_cause") if job.get(key)}
                 if status == "failed" else {})
        try:
            await asyncio.to_thread(_final_record, job, status, exit_code=code, **extra)
        except OSError:
            # Reconciliation retries the durable update after the disk becomes writable.
            logging.getLogger(__name__).exception("Could not finalize task registration")
    finally:
        try:
            if snapshot is not None:
                snapshot.unlink(missing_ok=True)
        finally:
            await asyncio.to_thread(lease.__exit__, None, None, None)
            if on_finished is not None:
                await asyncio.to_thread(on_finished)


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
                        if len(line) <= _DIAGNOSTIC_LINE_BYTES:
                            _diagnostic_exception(line.decode("utf-8", errors="replace").rstrip("\r"), job)
                        job["diagnostic_omitted_lines"] += 1
                        continue
                    if len(line) > _DIAGNOSTIC_LINE_BYTES:
                        safe, omitted = b"[oversized diagnostic line omitted]\n", True
                    else:
                        safe, omitted = _safe_diagnostic_line(line, job)
                    output.extend(safe)
                    job["diagnostic_omitted_lines"] += omitted
                oversized = False
            if len(buffer) > _DIAGNOSTIC_LINE_BYTES:
                if not oversized:
                    output.extend(b"[oversized diagnostic line omitted]\n")
                    job["diagnostic_omitted_lines"] += 1
                buffer, oversized = b"", True
            await _append_diagnostics(job, stream, output)
        if buffer and not oversized:
            safe, omitted = _safe_diagnostic_line(buffer, job)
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
    def __init__(self, config_root, result_root, limit=8, *, on_finished=None):
        self.config_root = require_directory(config_root, "config root")
        self.result_root = require_directory(result_root, "result root")
        self.limit, self.jobs = limit, {}
        self.on_finished = on_finished
        self.presets = workbench_presets.catalog(os.environ.get("PERF_WORKBENCH_PRESETS"))
        self.datasets = DatasetCatalog(self.config_root, workbench_presets.WORK / "datasets")
        self.lock = asyncio.Lock()

    def asset_lock(self):
        return AsyncFileLock(self.result_root / ".workbench-assets.lock")

    def preset_override(self, name):
        path = self.config_root / ".scenario-state" / self.presets[name][1].name
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("场景目录无效。")
        return path

    def configs(self):
        try:
            titles, groups = {}, {}
            for name, (title, _, group) in self.presets.items():
                override = self.preset_override(name)
                if override.exists():
                    if not override.stat().st_size:
                        continue
                    title, group = task_records.scenario_header(override)
                titles[name] = title
                if group:
                    groups[name] = group
            paths = [path for path in self.config_root.rglob("*")
                     if path.suffix in {".yaml", ".yml"} and path.is_file()
                     and not any(part.startswith(".") for part in path.relative_to(self.config_root).parts)
                     and path.resolve().is_relative_to(self.config_root)]
        except OSError:
            raise ValueError("config root is not readable") from None
        names = [*titles, *sorted(str(path.relative_to(self.config_root)) for path in paths)]
        listing = {"configs": names, "titles": titles} if self.presets else {"configs": names}
        if groups:
            listing["groups"] = groups
        return listing

    def config_path(self, name):
        if not isinstance(name, str) or not name or "\x00" in name:
            raise ValueError("请选择已有的场景。")
        if name in self.presets:
            override = self.preset_override(name)
            if not override.exists():
                return self.presets[name][1]
            if not override.stat().st_size:
                raise web.HTTPNotFound(text="场景已删除。")
            return override
        if Path(name).is_absolute() or any(part.startswith(".") for part in Path(name).parts):
            raise ValueError("select an existing YAML inside config root")
        try:
            path = (self.config_root / name).resolve(strict=True)
        except FileNotFoundError:
            raise ValueError("select an existing YAML inside config root") from None
        if (not path.is_file() or not path.is_relative_to(self.config_root)
                or any(part.startswith(".") for part in path.relative_to(self.config_root).parts)
                or path.suffix not in {".yaml", ".yml"}):
            raise ValueError("select an existing YAML inside config root")
        return path

    def scenario_source(self, name):
        path = self.config_path(name)
        with path.open("rb") as stream:
            raw = stream.read(262145)
        if len(raw) > 262144:
            raise ValueError("在线编辑支持最大 256 KB 的 YAML 文件。")
        try:
            content = raw.decode("utf-8")
            workbench_presets.check_shared_inspector_keys(content)
            return {"content": content, "revision": hashlib.sha256(raw).hexdigest()}
        except UnicodeDecodeError:
            raise ValueError("场景文件需要使用 UTF-8 编码。") from None

    def ensure_revision(self, name, revision):
        if revision is not None and self.scenario_source(name)["revision"] != revision:
            raise web.HTTPConflict(text="场景已被修改，请重新打开后再操作。")

    def editable_scenario(self, name):
        if isinstance(name, str) and name in self.presets:
            self.config_path(name)
            target = self.preset_override(name)
            target.parent.mkdir(exist_ok=True, mode=0o700)
            return target
        if (not isinstance(name, str) or not name or "\\" in name or "\x00" in name
                or any(part in {"", ".", ".."} for part in name.split("/"))
                or name.startswith("preset:")):
            raise ValueError("请选择已有的自定义场景。")
        path = self.config_path(name)
        if path != self.config_root / name or any(path == source.resolve() for _, source, _ in self.presets.values()):
            raise ValueError("仅可修改或删除自定义场景文件。")
        return path

    def remove_scenario(self, name, revision=None):
        try:
            with FileLock(self.config_root / ".scenarios.lock", timeout=10):
                target = self.editable_scenario(name)
                self.ensure_revision(name, revision)
                if name in self.presets:
                    # An empty override keeps the preset deleted after a service restart.
                    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as marker:
                        pass
                    try:
                        os.replace(marker.name, target)
                    finally:
                        Path(marker.name).unlink(missing_ok=True)
                else:
                    target.unlink()
        except OSError:
            raise ValueError("无法删除场景，请检查服务端场景目录权限。") from None

    def upload(self, name, content, *, replace=False, revision=None):
        from .config import load_config
        from .control_config import config_summary
        from perf_benchmark.plugins import create_registry

        if not replace and (not isinstance(name, str) or not name or len(name) > 160
                or Path(name).name != name or any(c in name for c in ('/', '\\', '\x00'))
                or name.startswith('.') or name.startswith('preset:') or Path(name).suffix not in {'.yaml', '.yml'}):
            raise ValueError('upload requires a YAML filename')
        target = self.editable_scenario(name) if replace else self.config_root / name
        if (not isinstance(content, str) or not content.strip()
                or len(content.encode('utf-8')) > 262144):
            raise ValueError('upload requires a YAML filename and nonempty content up to 256 KB')
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                             prefix='.upload-', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            try:
                workbench_presets.check_shared_inspector_keys(content)
                template = workbench_presets.read_template(temporary)
                if template:
                    config = template.config
                    fields = {pointer for places in template.bindings.values() for pointer, _, _ in places}
                    registry = create_registry()
                    pipeline = config["pipeline"]
                    if set(pipeline) != set(registry.STAGES):
                        raise ValueError("invalid template stages")
                    for stage in registry.STAGES[:-1]:
                        if template.dataset_policy is not None and stage in {"loader", "normalization"}:
                            continue  # These settings are completed and validated against the selected dataset at launch.
                        binding = pipeline[stage]
                        spec = registry.resolve(stage, binding["plugin"])
                        settings = binding.get("settings", {})
                        if not isinstance(settings, dict):
                            raise ValueError("invalid template settings")
                        if not any(key.startswith(f"/pipeline/{stage}/settings/") for key in fields):
                            spec.settings_parser(settings)
                    for index, binding in enumerate(pipeline["exporter"].get("plugins", [])):
                        spec = registry.resolve("exporter", binding["plugin"])
                        prefix = f"/pipeline/exporter/plugins/{index}/settings/"
                        if not any(key.startswith(prefix) for key in fields):
                            spec.settings_parser(binding.get("settings", {}))
                else:
                    config, _ = load_config(temporary)
                    create_registry().bind_pipeline(config.get('pipeline', {}))
                config_summary(temporary)
            except workbench_presets.InvalidSweepTemplate:
                raise
            except Exception:
                # Validators may include arbitrary source values, including secrets.
                raise ValueError('场景校验失败：请检查 YAML 结构、插件名称及其设置。') from None
            try:
                if replace:
                    with FileLock(self.config_root / ".scenarios.lock", timeout=10):
                        self.ensure_revision(name, revision)
                        os.replace(temporary, self.editable_scenario(name))
                else:
                    os.link(temporary, target)
            except FileExistsError:
                raise web.HTTPConflict(text='同名场景已存在，请重命名文件后上传。') from None
            return name
        except OSError:
            raise ValueError('无法保存场景，请检查服务端场景目录权限。') from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _template(self, path, dataset, options, *, strict=True):
        selected = self.datasets.selected(dataset)
        adapter = selected["normalization"]["plugin"] if selected else None
        template = workbench_presets.read_template(path, adapter=adapter, options=options, strict=strict)
        if dataset is not None and (template is None or template.dataset_policy is None):
            raise ValueError("该场景已自行配置数据来源。")
        if selected and not self.datasets.compatible(selected, template.dataset_policy):
            raise ValueError("该模板与所选数据集的 Normalization 不兼容。")
        return template

    def preview(self, name, dataset, options):
        from .control_config import config_summary, summary_items

        path = self.config_path(name)
        try:
            template = self._template(path, dataset, options, strict=False)
        except (OSError, UnicodeError):
            raise ValueError("cannot read config summary") from None
        if not template or not (template.fields or template.dataset_policy or template.group):
            return {"config": name, **config_summary(path)}
        waiting = template.group == "dataset" and dataset is None
        result = {"config": name, "items": [] if waiting else summary_items(template.config, fixed_only=True),
                  "fields": {} if waiting else workbench_presets.preview_fields(template)}
        if template.group:
            result.update(group=template.group, controls={} if waiting else template.controls)
        if template.dataset_policy is not None:
            result["dataset"] = self.datasets.preview(template.dataset_policy)
        return result

    async def start(self, name, parameters=None, dataset=None, options=None, *, replay_owner=None):
        path = self.config_path(name)
        base = self.presets[name][1].parent if name in self.presets else path.parent
        template = await asyncio.to_thread(self._template, path, dataset, options)
        effective_yaml = environment = None
        if template:
            template.base_dir = base
            effective_yaml, extra = await workbench_presets.launch_yaml(
                template, parameters, catalog=self.datasets, selection=dataset,
            )
            environment = {**os.environ, **extra, "PERF_WORKBENCH_TEMPLATE_DIR": str(base),
                           FORM_CREDENTIAL_NAMES_ENV: ",".join(extra)}
        elif parameters is not None or dataset is not None:
            raise ValueError("该配置不支持场景表单参数。")
        elif path.parent != base:
            effective_yaml = await asyncio.to_thread(path.read_text, encoding="utf-8")
            environment = {**os.environ, "PERF_WORKBENCH_TEMPLATE_DIR": str(base),
                           FORM_CREDENTIAL_NAMES_ENV: ""}
        require_writable(self.result_root)
        async with self.lock:
            while len(self.jobs) >= self.limit:
                completed = next((key for key, value in self.jobs.items() if value["process"].returncode is not None), None)
                if completed is None:
                    raise web.HTTPTooManyRequests(text="local running process limit reached")
                await asyncio.shield(self.jobs[completed]["capture"])
                self.jobs.pop(completed)
            active = tuple(value["log"] for value in self.jobs.values() if value["diagnostic_state"] == "capturing")
            loop = asyncio.get_running_loop()
            opening = loop.run_in_executor(None, task_records.register, self.result_root, name, path,
                                           _open_job_log, active, template.dataset_binding if template else None,
                                           replay_owner)
            log = stream = snapshot = None
            lease = None
            transferred = cancelled = keep_log = False
            try:
                while True:
                    try:
                        record, lease, log, stream = await asyncio.shield(opening)
                        break
                    except asyncio.CancelledError:
                        # Repeated cancellation must not cancel the executor
                        # Future or lose the worker's eventual opened stream.
                        cancelled = True
                    except OSError:
                        raise ValueError("cannot create process diagnostics") from None
                if cancelled:
                    raise asyncio.CancelledError
                identifier = record["id"]
                database = log.parent / "results.sqlite"
                job = {"record": record, "sqlite": str(database), "log": str(log),
                       "diagnostic_state": "capturing", "diagnostic_error": None, "diagnostic_bytes": 0,
                       "diagnostic_truncated": False, "diagnostic_omitted_lines": 0}
                try:
                    if task_records.stop_requested(log.parent):
                        await asyncio.to_thread(_final_record, job, "cancelled")
                        keep_log = True
                        return identifier
                    if effective_yaml is not None:
                        snapshot = database.parent / ".launch.yaml"
                        fd = os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        with os.fdopen(fd, "w", encoding="utf-8") as output:
                            output.write(effective_yaml)
                        path = snapshot
                    process = await asyncio.create_subprocess_exec(
                        sys.executable, "-m", "perf_benchmark", "run", str(path),
                        "--task-id", identifier, "--task-name", record["name"],
                        "--output-database", str(database), stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT, start_new_session=os.name == "posix",
                        **({"env": environment} if environment is not None else {}))
                except OSError as exc:
                    kind = type(exc).__name__
                    await asyncio.to_thread(_final_record, job, "failed", launch_error="无法启动压测进程。",
                                            diagnostic_exception=kind if kind in DIAGNOSTIC_EXCEPTION_TYPES else "OSError")
                    keep_log = True
                    return identifier
                job["process"] = process
                job["capture"] = asyncio.create_task(_watch_task(job, stream, snapshot, lease, self.on_finished))
                self.jobs[identifier] = job
                transferred = True
                return identifier
            finally:
                try:
                    if snapshot is not None and not transferred:
                        snapshot.unlink(missing_ok=True)
                    if stream is not None and not transferred:
                        def discard():
                            try:
                                if keep_log:
                                    stream.close()
                                else:
                                    _discard_unowned_job_log(log, stream)
                                    task_records.write_record(log.parent, {**record, "status": "cancelled",
                                        "finished_at": datetime.now(timezone.utc).isoformat()})
                            finally:
                                lease.__exit__(None, None, None)
                        cleanup = loop.run_in_executor(None, discard)
                        while True:
                            try:
                                await asyncio.shield(cleanup)
                                break
                            except asyncio.CancelledError:
                                cancelled = True
                finally:
                    if cancelled:
                        raise asyncio.CancelledError

    async def jobs_page(self, service, query):
        handles = self.jobs.copy()
        for job in handles.values():
            if job["process"].returncode is not None:
                await asyncio.shield(job["capture"])

        def page():
            records = service.catalog.runs(query, managed_only=True)
            jobs = []
            for row in records["items"]:
                identifier = row["id"]
                handle = handles.get(identifier)
                if handle is None:
                    directory = self.result_root / "runs" / identifier
                    try:
                        registration = task_records.read_record(directory)
                    except (OSError, ValueError):
                        continue  # Removed or unreadable since the catalog snapshot.
                    process_state = row["process_state"]
                    can_cancel = process_state == "running"
                    exit_code = registration.get("exit_code")
                    config = registration.get("config")
                    diagnostic = dict(log=str(directory / "task.log"),
                        diagnostic_state="complete" if process_state == "exited" else "capturing",
                        diagnostic_error=None, diagnostic_truncated=False, diagnostic_omitted_lines=0)
                else:
                    exit_code = handle["process"].returncode
                    can_cancel = exit_code is None
                    process_state = "running" if can_cancel else "exited"
                    config = handle["record"]["config"]
                    diagnostic = handle
                jobs.append(dict(id=identifier, run_id=identifier, name=row["name"], config=config,
                    status=row["status"], failure_reason=row.get("failure_reason"),
                    process_state=process_state, can_cancel=can_cancel, exit_code=exit_code,
                    sqlite=str(self.result_root / "runs" / identifier / "results.sqlite"),
                    diagnostics=self.diagnostics(diagnostic)))
            return {"jobs": jobs, "page": records["page"], "page_size": records["page_size"], "total": records["total"]}

        return await service.read(page)

    def diagnostics(self, job):
        from .task_retention import TaskBusyError, task_lease

        result = {"state": job["diagnostic_state"], "file": job["log"],
                  "error": job["diagnostic_error"], "tail": "", "content_policy": "structure_only",
                  "log_truncated": job["diagnostic_truncated"], "omitted_lines": job["diagnostic_omitted_lines"]}
        try:
            path = Path(job["log"])
            with task_lease(self.result_root, path.parent.name, timeout=0.5), open(path, "rb", opener=task_records.open_artifact_readonly) as stream:
                result.update(task_records.read_diagnostic_tail(stream))
        except (OSError, ValueError, TaskBusyError) as exc:
            if isinstance(exc, FileNotFoundError):
                result.update(state="unavailable", error=None)
            else:
                result.update(state="failed", error=type(exc).__name__)
        return result

    async def cancel(self, identifier):
        directory = task_records.managed_directory(self.result_root, identifier)
        if directory is None:
            raise web.HTTPNotFound(text="任务不存在")
        job = self.jobs.get(identifier)
        if job and job["process"].returncode is not None:
            await asyncio.shield(job["capture"])
        signal_child = job is not None and os.name == "posix"
        status = await asyncio.to_thread(task_stop.request, directory, owned=signal_child)
        if status is None and signal_child and not job.get("cancel_requested"):
            job["cancel_requested"] = True
            try:
                job["process"].send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
        if status is None and job:
            try:
                await asyncio.wait_for(asyncio.shield(job["capture"]), task_stop.GRACE_SECONDS + 1)
            except TimeoutError:
                if job["process"].returncode is None:
                    try:
                        if os.name == "posix":
                            os.killpg(job["process"].pid, signal.SIGKILL)
                        else:
                            job["process"].kill()
                    except ProcessLookupError:
                        pass
                await asyncio.shield(job["capture"])
        if status is None:
            deadline = asyncio.get_running_loop().time() + task_stop.GRACE_SECONDS + 5
            recover_at = deadline - 5
            while True:
                status = await asyncio.to_thread(task_stop.reconcile, directory)
                if status in task_stop.TERMINAL:
                    break
                now = asyncio.get_running_loop().time()
                if not job and now >= recover_at:
                    await asyncio.to_thread(task_stop.kill_unresponsive_child, directory)
                    recover_at = float("inf")
                if now >= deadline:
                    raise web.HTTPConflict(text="正在停止，等待压测进程退出")
                await asyncio.sleep(0.2)
        if status != "cancelled":
            raise web.HTTPConflict(text="任务已结束")

    async def close(self):
        async def close_job(identifier, job):
            if job["process"].returncode is None:
                try:
                    await self.cancel(identifier)
                except web.HTTPConflict:
                    pass
            await asyncio.shield(job["capture"])

        await asyncio.gather(*(close_job(key, job) for key, job in self.jobs.items()))
        self.jobs.clear()


def same_origin(request, *, content_type="application/json"):
    origin = request.headers.get("Origin")
    if origin is not None and origin != f"{request.scheme}://{request.host}":
        raise web.HTTPForbidden(text="cross-origin control is not permitted")
    if request.content_type != content_type:
        raise web.HTTPUnsupportedMediaType()


async def asset_endpoint(request):
    kind = request.match_info["kind"]
    directory = workbench_presets.WORK / ("tokenizer" if kind == "tokenizers" else "datasets")
    control = request.app[CONTROL]
    try:
        if request.method == "GET":
            value = await asyncio.to_thread(workbench_assets.catalog, directory, kind)
        elif request.match_info["operation"] == "upload":
            same_origin(request, content_type="multipart/form-data")
            value = await workbench_assets.upload(request, directory, kind)
        else:
            from .results.service import SERVICE
            from .task_retention import has_active_tasks

            same_origin(request)
            body = await request.clone(client_max_size=4096).json()
            if not isinstance(body, dict) or set(body) != {"name"}:
                raise ValueError("请选择要删除的资源。")
            async with control.asset_lock():
                service = request.app[SERVICE]
                if (any(job["process"].returncode is None for job in control.jobs.values())
                        or await asyncio.to_thread(has_active_tasks, control.result_root)
                        or (await service.read(lambda: service.catalog.runs({"status": "running"})))["total"]):
                    raise web.HTTPConflict(text="有测试正在运行，请结束后再删除资源。")
                binding = control.datasets.remove_asset if kind == "datasets" else None
                value = await workbench_assets.finish_io(
                    workbench_assets.remove, directory, kind, body["name"], binding)
    except Timeout:
        raise web.HTTPConflict(text="资源目录正在更新，请稍后重试。") from None
    except OSError:
        raise ValueError("无法读写资源目录，请检查目录权限、磁盘空间和文件路径。") from None
    return web.json_response(value)


async def dataset_endpoint(request):
    control = request.app[CONTROL]
    catalog = control.datasets
    try:
        if request.method == "GET":
            value = await asyncio.to_thread(catalog.listing)
        else:
            same_origin(request)
            body = await request.clone(client_max_size=64 * 1024).json()
            operation = catalog.save if request.match_info["operation"] == "save" else catalog.delete
            async with control.asset_lock():
                value = await workbench_assets.finish_io(operation, body)
    except OSError:
        raise ValueError("无法读写数据集登记，请检查目录权限和磁盘空间。") from None
    return web.json_response(value)


async def endpoint(request):
    control = request.app[CONTROL]
    action = request.match_info["action"]
    if request.method == "GET":
        if action == "config":
            query = request.query
            if (not query.get("name") or set(query) - {"name", "dataset", "revision", "options"}
                    or ("dataset" in query) != ("revision" in query)):
                raise ValueError("config summary requires config filename")
            dataset = {"id": query["dataset"], "revision": query["revision"]} if "dataset" in query else None
            try:
                options = orjson.loads(query["options"]) if "options" in query else None
            except orjson.JSONDecodeError:
                raise ValueError("场景选项无效。") from None
            value = await asyncio.to_thread(control.preview, query["name"], dataset, options)
        elif action == "template":
            name = request.query.get("name", "")
            if name.startswith("preset:") and name not in control.presets:
                raise web.HTTPNotFound()
            path = control.config_path(name)
            return web.Response(body=await asyncio.to_thread(workbench_presets.shareable_template, path), content_type="application/yaml",
                                headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(path.name, safe='')}"})
        elif action == "configs":
            value = await asyncio.to_thread(control.configs)
        else:
            from .results.service import SERVICE
            value = await control.jobs_page(request.app[SERVICE], dict(request.query))
    else:
        from .results.service import SERVICE
        same_origin(request)
        if action in {"upload", "update-scenario"}:
            request = request.clone(client_max_size=2 * 1024 * 1024)
        elif action in {"start", "models"}:
            request = request.clone(client_max_size=32 * 1024)
        value = await request.json()
        if action == "scenario-source":
            if not isinstance(value, dict) or set(value) != {"name"}:
                raise ValueError("请选择要查看的场景。")
            value = await asyncio.to_thread(control.scenario_source, value["name"])
        elif action in {"upload", "update-scenario"}:
            if not isinstance(value, dict) or set(value) - ({"revision"} if action == "update-scenario" else set()) != {"name", "content"}:
                raise ValueError("upload requires name and content")
            name = await asyncio.to_thread(control.upload, value["name"], value["content"],
                                           replace=action == "update-scenario", revision=value.get("revision"))
            value = ({"config": name, "revision": hashlib.sha256(value["content"].encode()).hexdigest()}
                     if action == "update-scenario" else {"config": name})
        elif action == "remove-scenario":
            if not isinstance(value, dict) or set(value) - {"revision"} != {"name"}:
                raise ValueError("请选择要删除的场景。")
            await asyncio.to_thread(control.remove_scenario, value["name"], value.get("revision"))
            value = {"removed": True}
        elif action == "models":
            if (not isinstance(value, dict) or set(value) - {"options", "dataset"} != {"config", "parameters"}
                    or not isinstance(value["config"], str)):
                raise ValueError("模型发现需要场景和连接参数。")
            path = control.config_path(value["config"])
            template = await asyncio.to_thread(control._template, path, value.get("dataset"), value.get("options"))
            value = {"models": await workbench_presets.preview_models(template, value["parameters"])}
        elif action == "start":
            if (not isinstance(value, dict) or set(value) - {"config", "parameters", "dataset", "options"}
                    or not isinstance(value.get("config"), str)):
                raise ValueError("start requires config filename")
            token = secrets.token_hex(32)
            owner = owner_digest(token)
            async with control.asset_lock():
                value = {"id": await control.start(value["config"], value.get("parameters"),
                                                   value.get("dataset"), value.get("options"),
                                                   replay_owner=owner)}
            await asyncio.to_thread(request.app[SERVICE].catalog.invalidate)
            response = web.Response(body=orjson.dumps(value), content_type="application/json")
            run_path = request.path.removesuffix("/control/start") + f"/runs/{value['id']}"
            response.set_cookie(replay_cookie_name(owner), token, path=run_path, httponly=True,
                                samesite="Strict", secure=request.secure, max_age=365 * 86400)
            return response
        elif action == "delete":
            from .task_retention import delete_task, TaskBusyError
            if not isinstance(value, dict) or set(value) != {"id"} or not task_records.valid_task_id(value["id"]):
                raise ValueError("delete requires a valid task ID")
            identifier = value["id"]
            async with control.lock:
                job = control.jobs.get(identifier)
                if job is not None and job["process"].returncode is None:
                    raise web.HTTPConflict(text="任务仍在运行，请先取消任务")
                if job is not None:
                    await asyncio.shield(job["capture"])
                try:
                    value = await asyncio.to_thread(delete_task, control.result_root, identifier)
                except FileNotFoundError:
                    raise web.HTTPNotFound(text="任务不存在") from None
                except TaskBusyError:
                    raise web.HTTPConflict(text="任务正在使用，请稍后重试") from None
                control.jobs.pop(identifier, None)
                await asyncio.to_thread(request.app[SERVICE].catalog.invalidate)
        else:
            if not isinstance(value, dict) or set(value) != {"id"}:
                raise ValueError("cancel requires process handle id")
            await control.cancel(value["id"])
            await asyncio.to_thread(request.app[SERVICE].catalog.invalidate)
            value = {"cancel_requested": True}
    return web.Response(body=orjson.dumps(value), content_type="application/json")


def add_routes(app, config_root, result_root):
    from .results.service import SERVICE
    app[CONTROL] = RunControl(config_root, result_root, on_finished=app[SERVICE].catalog.invalidate)
    app.router.add_get("/api/control/{action:configs|config|template|jobs}", endpoint)
    app.router.add_post("/api/control/{action:start|models|cancel|upload|delete|update-scenario|remove-scenario|scenario-source}", endpoint)
    app.router.add_get("/api/control/assets/{kind:tokenizers|datasets}", asset_endpoint)
    app.router.add_post("/api/control/assets/{kind:tokenizers|datasets}/{operation:upload|delete}", asset_endpoint)
    app.router.add_get("/api/control/datasets", dataset_endpoint)
    app.router.add_post("/api/control/datasets/{operation:save|delete}", dataset_endpoint)
    async def cleanup(app):
        await app[CONTROL].close()
    app.on_cleanup.append(cleanup)

    async def retention(app):
        from .task_retention import cleanup_tasks, recover_inactive_tasks

        stopping = asyncio.Event()
        root = app[CONTROL].result_root

        async def sweep():
            while not stopping.is_set():
                try:
                    await asyncio.to_thread(recover_inactive_tasks, root)
                    await asyncio.to_thread(cleanup_tasks, root)
                    await asyncio.to_thread(app[SERVICE].catalog.invalidate)
                except (OSError, ValueError, RuntimeError):
                    logging.getLogger(__name__).exception("Task maintenance did not finish")
                try:
                    await asyncio.wait_for(stopping.wait(), timeout=3600)
                except TimeoutError:
                    pass

        worker = asyncio.create_task(sweep())
        try:
            yield
        finally:
            stopping.set()
            await worker

    app.cleanup_ctx.append(retention)
