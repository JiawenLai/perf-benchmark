"""Static workbench and browser navigation; formal data uses existing APIs."""
import asyncio
from pathlib import Path
import re
from urllib.parse import urlsplit

from aiohttp import ClientError, web

from .benchmark_hub import BenchmarkHub
from .observation import BACKENDS, CLIENT

WORKBENCH = web.AppKey("workbench", dict)
GRAFANA_HEALTH = web.AppKey("grafana_health_url", str)
HUB = web.AppKey("benchmark_hub", BenchmarkHub)
ASSETS = Path(__file__).parent.parent / "workbench"
LANDSCAPE = Path(__file__).with_name("benchmark-valley.js")


def public_url(value, option="grafana-url"):
    if not value:
        return None
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment
            or any(c.isspace() for c in value)):
        raise ValueError(f"{option} must be an HTTP(S) URL without credentials, query or fragment")
    return value.rstrip("/")


async def settings(request):
    configured = request.app[WORKBENCH]
    health_url = request.app.get(GRAFANA_HEALTH)
    if health_url is None:
        return web.json_response(configured)

    async def ready(url):
        try:
            async with asyncio.timeout(0.75):
                async with request.app[CLIENT].get(url, allow_redirects=False) as response:
                    return response.status == 200
        except (ClientError, TimeoutError):
            return False

    grafana, tempo = await asyncio.gather(ready(health_url), ready(request.app[BACKENDS]["tempo"] + "/ready"))
    return web.json_response({**configured, "grafana_url": configured["grafana_url"] if grafana else None,
                              "grafana_available": grafana, "tempo_available": tempo})


def workbench_index():
    path = ASSETS / "index.html"
    if ASSETS.is_symlink() or path.is_symlink() or not path.is_file():
        return None
    return path


async def index(request):
    path = workbench_index()
    if path is None:
        raise web.HTTPServiceUnavailable(text="Workbench assets are not built; run npm ci and npm run build in frontend")
    return web.FileResponse(path)


async def benchmarks(request):
    hub = request.app[HUB]
    fonts = {}
    directory = ASSETS / "assets"
    if not ASSETS.is_symlink() and not directory.is_symlink():
        for name in hub.font_names:
            path = next((
                path for path in directory.glob(f"{name}-latin-wght-normal-*.woff2")
                if path.is_file() and not path.is_symlink()
            ), None)
            if path is not None:
                fonts[name] = request.app.router["workbench_asset"].url_for(name=path.name).path
    landscape_url = request.app.router["benchmark_landscape"].url_for().path
    return web.Response(text=hub.render(font_urls=fonts, landscape_url=landscape_url), content_type="text/html")


async def benchmark_landscape(request):
    if LANDSCAPE.is_symlink() or not LANDSCAPE.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(LANDSCAPE)


async def benchmark_health(request):
    if workbench_index() is None:
        return web.Response(status=503)
    return web.Response(status=204, headers={"X-Benchmark-Service": "perf-benchmark"})


async def open_benchmark(request):
    hub = request.app[HUB]
    service = request.match_info["service"]
    if service not in hub.services:
        raise web.HTTPNotFound()
    destination = await asyncio.to_thread(
        hub.destination,
        service,
        home="/",
        scheme=request.scheme,
        host=request.host,
        own_ready=workbench_index() is not None,
    )
    if destination is None:
        return web.Response(
            status=404, text=hub.render(unavailable=service), content_type="text/html"
        )
    return web.Response(status=302, headers={"Location": destination})


async def asset(request):
    name = request.match_info["name"]
    # Vite emits flat content-hashed files. Never follow symlinks or expose a directory.
    if not re.fullmatch(r"[A-Za-z0-9_.-]+-[A-Za-z0-9_-]{8,}\.(?:js|css|woff2|svg)", name):
        raise web.HTTPNotFound()
    path = ASSETS / "assets" / name
    if ASSETS.is_symlink() or path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"})


def add_routes(app, *, control_enabled, grafana_url, grafana_health_url=None):
    app[WORKBENCH] = {"control_enabled": control_enabled, "grafana_url": public_url(grafana_url)}
    if health_url := public_url(grafana_health_url, "grafana-health-url"):
        app[GRAFANA_HEALTH] = health_url
    app[HUB] = BenchmarkHub("perf-benchmark")
    app.router.add_get("/", index)
    app.router.add_get("/benchmarks", benchmarks)
    app.router.add_get("/benchmarks/landscape.js", benchmark_landscape, name="benchmark_landscape")
    app.router.add_get("/benchmarks/health", benchmark_health)
    app.router.add_get("/benchmarks/open/{service}", open_benchmark)
    app.router.add_get("/assets/{name}", asset, name="workbench_asset")
    app.router.add_get("/api/workbench", settings)
