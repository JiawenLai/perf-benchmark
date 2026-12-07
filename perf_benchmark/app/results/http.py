"""HTTP routes for read-only benchmark results."""

import asyncio
import sqlite3
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import web
import duckdb
import orjson
from .service import SERVICE, ResultsService

@web.middleware
async def errors(request, handler):
    try:
        response = await handler(request)
    except ValueError as exc:
        reason = str(exc)
        if reason == "trial_not_in_run":
            response = web.Response(status=404, text="Trial not found in Run")
        elif reason in {"detail_expired", "detail_unavailable", "detail_unavailable_in_summary", "detail_source_changed"}:
            response = web.json_response({"availability": "unavailable", "reason": reason},
                                     status={"detail_expired": 410, "detail_unavailable": 404,
                                             "detail_unavailable_in_summary": 404, "detail_source_changed": 409}[reason])
        else:
            response = web.Response(status=400, text=reason)
    except web.HTTPException as exc:
        response = web.Response(status=exc.status, text=exc.text, headers=exc.headers)
    if request.match_info.route.name != "workbench_asset" or response.status not in {200, 304}:
        response.headers["Cache-Control"] = "no-store"
    return response


async def endpoint(request):
    service = request.app[SERVICE]
    query = dict(request.query)
    if "run_id" not in request.match_info:
        data = await service.read(lambda: service.catalog.runs(query))
    else:
        operation = request.match_info.get("operation", "run")
        if operation not in {"run", "trials", "stages", "metrics", "series", "requests", "request-top", "turn", "attempts", "groups", "targets", "timeline", "statistics", "windows", "evidence", "comparison-options", "response-quality", "response-quality-details", "inspection-summary", "inspections"}:
            raise web.HTTPNotFound()
        try:
            data = await service.read(lambda: service.query(request.match_info["run_id"], operation, query))
        except (sqlite3.DatabaseError, duckdb.Error, OSError, web.HTTPServiceUnavailable) as exc:
            if operation != "inspection-summary":
                raise
            return web.json_response({"items": [{
                "availability": "unavailable", "worker_state": "read_failed", "reason": type(exc).__name__,
                "issue_count": None, "auto_count": None, "review_count": None,
                "issue_stat": -3, "auto_stat": -3, "review_stat": -3,
            }]})
        if operation == 'timeline':
            from .observation import enrich_timeline
            await enrich_timeline(request, data)
        if operation == "run":
            data["items"][0]["launch_available"] = await service.read(lambda: _launch_directory(request)) is not None
            data["summary"] = [{key: value for key, value in data.items()
                                if key not in {"items", "outputs", "coverage", "summary"}}]
    return web.Response(body=orjson.dumps(data), content_type="application/json")


async def comparison_endpoint(request):
    from perf_benchmark.app.control import same_origin
    from perf_benchmark.plugins.metrics.standard import StandardMetrics, parse_settings
    same_origin(request)
    payload = await request.json()
    if not isinstance(payload, dict) or set(payload) != {"baseline", "candidate", "specification"}:
        raise ValueError("comparison requires baseline, candidate and specification")
    service = request.app[SERVICE]
    def compare():
        return StandardMetrics(parse_settings({})).compare(service.catalog.reader(payload["baseline"]),
            service.catalog.reader(payload["candidate"]), payload["specification"])
    result = await service.read(compare)
    return web.Response(body=orjson.dumps(result), content_type="application/json")


async def health(request):
    return web.json_response({"status": "ready"})


@web.middleware
async def task_access(request, handler):
    from ..task_records import managed_directory, valid_task_id
    from ..task_retention import task_lease, TaskBusyError

    root = request.app[SERVICE].catalog.root
    ids = [request.match_info.get("run_id")]
    if request.path == "/api/compare" and request.content_type == "application/json":
        payload = await request.json()
        ids = [payload.get(k) for k in ("baseline", "candidate")] if isinstance(payload, dict) else []
    ids = [identifier for identifier in ids if valid_task_id(identifier)]
    if not ids:
        return await handler(request)
    leases = ExitStack()

    def acquire():
        for identifier in ids:
            if managed_directory(root, identifier):
                leases.enter_context(task_lease(root, identifier, timeout=0.5))

    try:
        try:
            await request.app[SERVICE].read(acquire)
        except FileNotFoundError:
            raise web.HTTPNotFound(text="Task not found") from None
        except TaskBusyError:
            raise web.HTTPServiceUnavailable(text="任务正在清理，请稍后重试", headers={"Retry-After": "1"}) from None
        return await handler(request)
    finally:
        await asyncio.to_thread(leases.close)


def _launch_directory(request):
    from ..control import CONTROL
    from ..launch_record import REPLAY_COOKIE_PREFIX, launch_available
    from ..task_records import managed_directory, read_record

    if CONTROL not in request.app or not any(name.startswith(REPLAY_COOKIE_PREFIX) for name in request.cookies):
        return None
    service = request.app[SERVICE]
    directory = managed_directory(service.catalog.root, request.match_info["run_id"])
    if directory is not None:
        try:
            if launch_available(directory, read_record(directory), request.cookies):
                return directory
        except FileNotFoundError:
            pass
    return None


async def launch_artifact(request):
    from ..control import same_origin
    from ..launch_record import LAUNCH_FILE
    from ..task_records import open_artifact_readonly

    same_origin(request)
    body = await request.json()
    if not isinstance(body, dict) or set(body) != {"preview"} or type(body["preview"]) is not bool:
        raise ValueError("无效的启动 YAML 请求。")

    def read():
        directory = _launch_directory(request)
        if directory is None:
            raise web.HTTPNotFound()
        try:
            with open(directory / LAUNCH_FILE, "rb", opener=open_artifact_readonly) as stream:
                if body["preview"]:
                    limit = 262144
                    content = stream.read(limit + 1)
                    return {"text": content[:limit].decode("utf-8", errors="replace"),
                            "truncated": len(content) > limit}
                return {"text": stream.read().decode("utf-8"), "truncated": False}
        except FileNotFoundError:
            raise web.HTTPNotFound() from None

    return web.json_response(await request.app[SERVICE].read(read))


async def artifact(request):
    from ..task_records import managed_directory, open_artifact_readonly, read_diagnostic_tail
    service = request.app[SERVICE]
    run_id = request.match_info["run_id"]
    directory = managed_directory(service.catalog.root, run_id)
    filename = request.match_info["filename"]
    if directory and (directory / filename).is_symlink():
        raise web.HTTPNotFound()
    with ExitStack() as files:
        stream = None
        if directory and filename != "trial-metrics.csv":
            try:
                stream = files.enter_context(open(directory / filename, "rb", opener=open_artifact_readonly))
            except FileNotFoundError:
                pass
        if stream is None:
            if filename not in {"report.html", "trial-metrics.csv"}:
                raise web.HTTPNotFound()
            from .downloads import write_download
            temp = Path(files.enter_context(TemporaryDirectory())) / filename
            await service.read(lambda: write_download(service.catalog, run_id, temp, directory))
            stream = files.enter_context(temp.open("rb"))
        if filename == "task.log" and request.query.get("preview") == "tail":
            return web.json_response(await service.read(lambda: read_diagnostic_tail(stream)))
        content_type = {"report.html": "text/html", "trial-metrics.csv": "text/csv"}.get(filename, "text/plain")
        response = web.StreamResponse(headers={"Content-Type": content_type + "; charset=utf-8",
            "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})
        await response.prepare(request)
        while chunk := await asyncio.to_thread(stream.read, 131072):
            await response.write(chunk)
        await response.write_eof()
        return response


def create_app(root, *, config_root=None, prometheus_url="http://127.0.0.1:9090", tempo_url="http://127.0.0.1:3200",
               grafana_url=None, grafana_health_url=None):
    from .observation import add_routes
    from .web import add_routes as add_web

    app = web.Application(middlewares=[errors, task_access], client_max_size=1024)
    app[SERVICE] = ResultsService(root)
    add_web(app, control_enabled=config_root is not None, grafana_url=grafana_url, grafana_health_url=grafana_health_url)
    if config_root is not None:
        from perf_benchmark.app.control import add_routes as add_control
        add_control(app, config_root, root)
        app.router.add_post("/api/runs/{run_id}/launch.yaml", launch_artifact)
    app.router.add_post("/api/compare", comparison_endpoint)
    app.router.add_get("/health", health)
    app.router.add_get("/api/runs", endpoint)
    app.router.add_get("/api/runs/{run_id}", endpoint)
    app.router.add_get(r"/api/runs/{run_id}/{filename:report\.html|task\.log|trial-metrics\.csv}", artifact)
    add_routes(app, prometheus_url, tempo_url)
    app.router.add_get("/api/runs/{run_id}/{operation}", endpoint)
    return app


def serve(root, host="127.0.0.1", port=8088, **backends):
    web.run_app(create_app(root, **backends), host=host, port=port, access_log=None)
