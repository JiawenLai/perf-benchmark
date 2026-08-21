"""Local Web control plane backed by independent Run worker processes."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import uuid
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from aiohttp import web
from pydantic import ValidationError

from perf_benchmark.application.worker import RunWorkerSupervisor
from perf_benchmark.benchmark_definition import BenchmarkDefinition, compile_mapping
from perf_benchmark.datasets.preparation.profiles import built_in_profile_definitions
from perf_benchmark.protocols.plugins import PROTOCOLS
from perf_benchmark.results.baseline import analyze_baseline
from perf_benchmark.results.export_execution import execute_export
from perf_benchmark.results.reports import EXPORTERS, exporter_bindings
from perf_benchmark.config.loader import resolve_definition_paths
from perf_benchmark.core.diagnostics import sanitize_persisted


_RUNTIME_HEADERS_ENV = "PERF_RUN_EXTRA_HEADERS_JSON"


def _definition_envelope(
    definition: BenchmarkDefinition,
) -> tuple[dict[str, object], dict[str, dict[str, str]]]:
    raw = definition.model_dump(mode="json")
    runtime_headers: dict[str, dict[str, str]] = {}
    for activation in raw["activations"]:
        config = activation["config"]
        headers = config.get("extra_headers")
        if headers:
            runtime_headers[activation["name"]] = dict(headers)
    return {
        "definition": sanitize_persisted(raw),
        "runtime": {
            "extra_header_names": {
                name: sorted(headers) for name, headers in runtime_headers.items()
            }
        },
    }, runtime_headers


@dataclass(frozen=True, slots=True)
class WebRunRecord:
    run_id: str
    state: WebRunState
    database: Path
    error: str | None = None


class WebRunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WebRuntime(StrEnum):
    PYTHON = "python"


class WebExportFormat(StrEnum):
    HTML = "html"
    CSV = "csv"
    XLSX = "xlsx"


class WebRunManager:
    """Owns Web-created workers and reads their durable Run facts."""

    def __init__(self, root: Path, *, supervisor: RunWorkerSupervisor | None = None) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.exports = self.root / "exports"
        self.exports.mkdir(exist_ok=True)
        self.supervisor = supervisor or RunWorkerSupervisor(
            descriptor_dir=self.root / "workers"
        )
        self._records: dict[str, WebRunRecord] = {}
        self._waiters: dict[str, asyncio.Task[None]] = {}
        self._load_history()

    def _load_history(self) -> None:
        for config_path in sorted(self.root.glob("*.config.json")):
            run_id = config_path.name.removesuffix(".config.json")
            status_path = self.root / f"{run_id}.status.json"
            if not status_path.is_file():
                continue
            try:
                envelope = json.loads(config_path.read_text(encoding="utf-8"))
                definition = BenchmarkDefinition.model_validate(envelope["definition"])
                config = compile_mapping(definition.model_dump(mode="python"))
                status = json.loads(status_path.read_text(encoding="utf-8"))
                state = WebRunState(status["state"])
            except (OSError, KeyError, ValueError, json.JSONDecodeError):
                continue
            error = status.get("error")
            self._records[run_id] = WebRunRecord(
                run_id,
                state,
                config.results.database.resolve(),
                None if error is None else str(error),
            )

    async def create(self, payload: dict[str, Any]) -> WebRunRecord:
        try:
            runtime = WebRuntime(payload.get("runtime", WebRuntime.PYTHON))
        except ValueError as error:
            raise ValueError("the installed Web Runtime Adapter is 'python'") from error
        if runtime is not WebRuntime.PYTHON:
            raise ValueError("the installed Web Runtime Adapter is 'python'")
        raw_config = payload.get("config")
        if not isinstance(raw_config, dict):
            raise ValueError("config must be a JSON object")
        resolve_definition_paths(raw_config, base_dir=self.root)
        definition = BenchmarkDefinition.model_validate(raw_config)
        config = compile_mapping(definition.model_dump(mode="python"))
        run_id = uuid.uuid4().hex
        config_path = self.root / f"{run_id}.config.json"
        status_path = self.root / f"{run_id}.status.json"
        envelope, runtime_headers = _definition_envelope(definition)
        config_path.write_text(json.dumps(envelope, sort_keys=True), encoding="utf-8")
        record = WebRunRecord(run_id, WebRunState.QUEUED, config.results.database.resolve())
        self._records[run_id] = record
        await self.supervisor.start(
            run_id,
            (
                sys.executable,
                "-m",
                "perf_benchmark.cli.web_worker",
                "--config",
                config_path,
                "--status",
                status_path,
                "--run-id",
                run_id,
            ),
            env={
                **os.environ,
                _RUNTIME_HEADERS_ENV: json.dumps(runtime_headers, sort_keys=True),
            },
        )
        self._records[run_id] = WebRunRecord(run_id, WebRunState.RUNNING, record.database)
        self._waiters[run_id] = asyncio.create_task(self._wait(run_id, status_path))
        return self._records[run_id]

    async def _wait(self, run_id: str, status_path: Path) -> None:
        returncode = await self.supervisor.wait(run_id)
        value: dict[str, Any] = {}
        if status_path.is_file():
            try:
                value = json.loads(status_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                value = {}
        fallback = WebRunState.COMPLETED if returncode == 0 else WebRunState.FAILED
        state = WebRunState(value.get("state", fallback))
        error = value.get("error")
        current = self._records[run_id]
        self._records[run_id] = WebRunRecord(
            run_id, state, current.database, None if error is None else str(error)
        )

    async def cancel(self, run_id: str) -> WebRunRecord:
        self.get(run_id)
        await self.supervisor.cancel(run_id)
        current = self._records[run_id]
        self._records[run_id] = WebRunRecord(run_id, WebRunState.CANCELLED, current.database)
        return self._records[run_id]

    def get(self, run_id: str) -> WebRunRecord:
        try:
            return self._records[run_id]
        except KeyError as error:
            raise KeyError(f"unknown Run {run_id!r}") from error

    async def snapshot(self, run_id: str) -> dict[str, Any]:
        record = self.get(run_id)
        facts = await asyncio.to_thread(_read_run_facts, record.database, run_id)
        return {**_record_json(record), **facts}

    async def list(self) -> list[dict[str, Any]]:
        return [await self.snapshot(run_id) for run_id in reversed(tuple(self._records))]

    async def baseline(self, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        record = self.get(run_id)
        candidate = str(payload.get("candidate_trial_id", ""))
        baselines = payload.get("baseline_trial_ids")
        if not isinstance(baselines, list):
            raise ValueError("baseline_trial_ids must be an array")
        analysis = await asyncio.to_thread(
            analyze_baseline, record.database, candidate, tuple(map(str, baselines))
        )
        return asdict(analysis)

    async def export(self, run_id: str, format_name: str) -> Path:
        record = self.get(run_id)
        export_format = WebExportFormat(format_name)
        format_name = export_format.value
        suffix = {"html": ".html", "csv": ".csv", "xlsx": ".xlsx"}[format_name]
        output = self.exports / f"{run_id}{suffix}"
        plugin = {item.name: item for item in exporter_bindings((format_name,), comparison=True)}[
            format_name
        ]
        await asyncio.to_thread(
            execute_export,
            record.database,
            plugin,
            output,
            run_ids=(run_id,),
            options={"title": f"Run {run_id} - benchmark report"},
        )
        return output


def _record_json(record: WebRunRecord) -> dict[str, Any]:
    return {
        "run_id": record.run_id,
        "state": record.state,
        "database": str(record.database),
        "error": record.error,
    }


def _read_run_facts(database: Path, run_id: str) -> dict[str, Any]:
    if not database.is_file():
        return {
            "trials": [],
            "projection": [],
            "online_projection": [],
            "diagnostics": [],
        }
    connection = None
    try:
        connection = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
        run = connection.execute(
            "SELECT status,diagnostics_json,error FROM runs WHERE run_id=?", (run_id,)
        ).fetchone()
        trials = connection.execute(
            "SELECT trial_id,status,diagnostics_json,error FROM trials "
            "WHERE run_id=? ORDER BY started_at,trial_id",
            (run_id,),
        ).fetchall()
        points = connection.execute(
            "SELECT m.trial_id,m.metric,m.statistic,m.window,m.value,m.unit,m.availability "
            "FROM metric_points m JOIN trials t ON t.trial_id=m.trial_id "
            "WHERE t.run_id=? AND m.scope='trial' ORDER BY m.trial_id,m.metric,m.statistic LIMIT 500",
            (run_id,),
        ).fetchall()
        online = connection.execute(
            "SELECT t.trial_id,COUNT(DISTINCT l.request_id),COUNT(DISTINCT a.attempt_id),"
            "COUNT(DISTINCT CASE WHEN l.outcome='succeeded' THEN l.request_id END),"
            "COUNT(DISTINCT CASE WHEN l.outcome='failed' THEN l.request_id END) "
            "FROM trials t LEFT JOIN logical_requests l ON l.trial_id=t.trial_id "
            "LEFT JOIN request_results a ON a.request_id=l.request_id "
            "WHERE t.run_id=? GROUP BY t.trial_id ORDER BY t.trial_id",
            (run_id,),
        ).fetchall()
    except sqlite3.Error:
        return {
            "trials": [],
            "projection": [],
            "online_projection": [],
            "diagnostics": [],
        }
    finally:
        if connection is not None:
            connection.close()
    diagnostics: list[Any] = []
    if run and run[1]:
        diagnostics.extend(_json_list(run[1]))
    trial_values = []
    for trial_id, state, raw_diagnostics, error in trials:
        values = _json_list(raw_diagnostics)
        diagnostics.extend(values)
        trial_values.append(
            {"trial_id": trial_id, "state": state, "error": error, "diagnostics": values}
        )
    return {
        "fact_state": None if run is None else run[0],
        "fact_error": None if run is None else run[2],
        "trials": trial_values,
        "projection": [
            {
                "trial_id": row[0],
                "metric": row[1],
                "statistic": row[2],
                "window": row[3],
                "value": row[4],
                "unit": row[5],
                "availability": row[6],
            }
            for row in points
        ],
        "online_projection": [
            {
                "trial_id": row[0],
                "requests": row[1],
                "attempts": row[2],
                "succeeded": row[3] or 0,
                "failed": row[4] or 0,
            }
            for row in online
        ],
        "diagnostics": diagnostics,
    }


def _json_list(raw: str | None) -> list[Any]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else [value]


def create_web_app(manager: WebRunManager) -> web.Application:
    assets = Path(__file__).with_name("web_assets")
    app = web.Application(client_max_size=2 * 1024 * 1024)

    async def index(_request: web.Request) -> web.FileResponse:
        return web.FileResponse(assets / "index.html")

    async def catalog(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "profiles": sorted(item.name for item in built_in_profile_definitions()),
                "protocols": list(PROTOCOLS.names()),
                "runtimes": ["python"],
                "result_plugins": {
                    "reporters": ["console"],
                    "exporters": list(EXPORTERS.names()),
                    "sinks": ["mysql"],
                },
            }
        )

    async def list_runs(_request: web.Request) -> web.Response:
        return web.json_response({"runs": await manager.list()})

    async def create_run(request: web.Request) -> web.Response:
        record = await manager.create(await request.json())
        return web.json_response(_record_json(record), status=201)

    async def get_run(request: web.Request) -> web.Response:
        return web.json_response(await manager.snapshot(request.match_info["run_id"]))

    async def cancel_run(request: web.Request) -> web.Response:
        return web.json_response(_record_json(await manager.cancel(request.match_info["run_id"])))

    async def events(request: web.Request) -> web.StreamResponse:
        run_id = request.match_info["run_id"]
        manager.get(run_id)
        response = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            }
        )
        await response.prepare(request)
        event_id = int(request.headers.get("Last-Event-ID", "-1")) + 1
        previous = ""
        while True:
            snapshot = await manager.snapshot(run_id)
            encoded = json.dumps(snapshot, sort_keys=True)
            if encoded != previous:
                await response.write(
                    f"id: {event_id}\nevent: run\ndata: {encoded}\n\n".encode()
                )
                previous = encoded
                event_id += 1
            if WebRunState(snapshot["state"]) in {
                WebRunState.COMPLETED,
                WebRunState.FAILED,
                WebRunState.CANCELLED,
            }:
                break
            await asyncio.sleep(0.5)
        return response

    async def baseline(request: web.Request) -> web.Response:
        value = await manager.baseline(request.match_info["run_id"], await request.json())
        return web.json_response(value)

    async def export(request: web.Request) -> web.Response:
        run_id = request.match_info["run_id"]
        body = await request.json()
        output = await manager.export(run_id, str(body.get("format", "html")))
        return web.json_response({"download": f"/exports/{output.name}"})

    async def download(request: web.Request) -> web.FileResponse:
        path = (manager.exports / request.match_info["name"]).resolve()
        if path.parent != manager.exports or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    @web.middleware
    async def errors(request: web.Request, handler):
        try:
            return await handler(request)
        except (KeyError, ValueError, ValidationError, json.JSONDecodeError) as error:
            status = 404 if isinstance(error, KeyError) else 400
            return web.json_response({"error": str(error)}, status=status)

    app.middlewares.append(errors)
    app.router.add_static("/assets", assets)
    for method, path, handler in (
        ("get", "/", index), ("get", "/api/catalog", catalog),
        ("get", "/api/runs", list_runs), ("post", "/api/runs", create_run),
        ("get", "/api/runs/{run_id}", get_run),
        ("delete", "/api/runs/{run_id}", cancel_run),
        ("get", "/api/runs/{run_id}/events", events),
        ("post", "/api/runs/{run_id}/baseline", baseline),
        ("post", "/api/runs/{run_id}/export", export),
        ("get", "/exports/{name}", download),
    ):
        getattr(app.router, f"add_{method}")(path, handler)
    return app


def run_web(*, host: str, port: int, state_dir: Path) -> None:
    web.run_app(create_web_app(WebRunManager(state_dir)), host=host, port=port)


__all__ = ["WebRunManager", "WebRunRecord", "create_web_app", "run_web"]
