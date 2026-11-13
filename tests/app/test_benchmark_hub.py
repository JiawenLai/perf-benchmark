from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app
from perf_benchmark.app.results import web as workbench


async def test_hub_probes_peer_and_routes_to_ready_workbenches(tmp_path, monkeypatch):
    assets = tmp_path / "workbench"
    assets.mkdir()
    monkeypatch.setattr(workbench, "ASSETS", assets)
    monkeypatch.delenv("EVAL_BENCHMARK_PUBLIC_URL", raising=False)
    peer_ready = False
    probes = []

    async def peer_health(request):
        probes.append(request.method)
        service = "eval-benchmark" if peer_ready else "perf-benchmark"
        return web.Response(status=204, headers={"X-Benchmark-Service": service})

    peer = web.Application()
    peer.router.add_head("/eval/benchmarks/health", peer_health)
    async with TestServer(peer) as peer_server:
        monkeypatch.setenv("EVAL_BENCHMARK_INTERNAL_URL", str(peer_server.make_url("/eval/")))
        async with TestClient(TestServer(create_app(tmp_path))) as client:
            portal = await client.get("/benchmarks")
            assert portal.status == 200
            assert 'href="/benchmarks/open/eval-benchmark"' in await portal.text()
            assert (await client.head("/benchmarks/health")).status == 503
            own = await client.get("/benchmarks/open/perf-benchmark", allow_redirects=False)
            assert own.status == 404
            assert probes == []

            unavailable = await client.get("/benchmarks/open/eval-benchmark", allow_redirects=False)
            assert unavailable.status == 404
            assert unavailable.headers["Cache-Control"] == "no-store"
            assert 'href="/benchmarks/open/eval-benchmark">重试' in await unavailable.text()

            (assets / "index.html").write_text("workbench", encoding="utf-8")
            health = await client.head("/benchmarks/health")
            assert health.status == 204
            assert health.headers["X-Benchmark-Service"] == "perf-benchmark"
            own = await client.get("/benchmarks/open/perf-benchmark", allow_redirects=False)
            assert own.status == 302 and own.headers["Location"] == "/"

            peer_ready = True
            ready = await client.get("/benchmarks/open/eval-benchmark", allow_redirects=False)
            assert ready.status == 302
            assert ready.headers["Location"] == "http://127.0.0.1:5001/"
            assert probes == ["HEAD", "HEAD"]

        monkeypatch.setenv("EVAL_BENCHMARK_PUBLIC_URL", "https://eval.example.test")
        async with TestClient(TestServer(create_app(tmp_path))) as client:
            ready = await client.get("/benchmarks/open/eval-benchmark", allow_redirects=False)
            assert ready.status == 302
            assert ready.headers["Location"] == "https://eval.example.test/"


@pytest.mark.parametrize("url", ["http://peer/?", "http://peer/#", "http://peer/\x01"])
def test_hub_rejects_invalid_peer_urls(tmp_path, monkeypatch, url):
    monkeypatch.setenv("EVAL_BENCHMARK_PUBLIC_URL", url)
    with pytest.raises(ValueError, match="EVAL_BENCHMARK_PUBLIC_URL"):
        create_app(tmp_path)
