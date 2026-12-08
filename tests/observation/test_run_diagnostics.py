import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from perf_benchmark.integrations import run_diagnostics as dp


def test_run_board_owns_the_diagnostics():
    folder = Path(__file__).resolve().parents[2] / "deploy/observation"
    board = json.loads((folder / "overview.json").read_text())
    assert board["uid"] == "perf-run"
    (row,) = [p for p in board["panels"] if p["title"].startswith("2.5 ·")]
    queries = [t["expr"] for p in row["panels"] for t in p["targets"]]
    assert len(queries) >= 17
    for query in queries:
        assert 'benchmark_run_id="$run"' in query and 'observer_replay="0"' in query
        assert 'job="perf-benchmark"' in query and 'engine_instance=~"${instance}"' in query
        assert "deployment=" not in query and "or vector(0)" not in query
    for field in (
        "dp_running",
        "dp_waiting",
        "dp_stalled",
        "dp_tokens_per_second",
        "dp_ttft_mean_ms",
        "dp_itl_mean_ms",
        "service_ttft_mean_ms",
        "service_itl_mean_ms",
        "partial_stall",
        "generation_stalled",
        "scheduler_exception_total",
        "scheduler_watchdog_total",
        "collective_timeout_total",
        "dp_out_of_order_total",
        "log_errors",
        "log_rows",
    ):
        assert any("perf_benchmark_inference_" + field + "{" in q for q in queries)
    assert not (folder / "manual/soak-dashboard.json").exists()


def test_observer_metrics_are_bound_to_current_run_and_target(tmp_path, monkeypatch):
    client = pytest.importorskip("prometheus_client")
    target = SimpleNamespace(address="worker:8000", engine="", dp_size=None)
    run = "run-" + "a" * 32

    def query(url):
        selector = parse_qs(urlsplit(url).query)["query"][0]
        assert f'benchmark_run_id="{run}"' in selector and 'observer_id="observer-a"' in selector
        assert 'observer_replay="0"' in selector and 'job="inference"' in selector
        return {
            "data": {
                "result": [
                    {
                        "metric": {"__name__": "vllm:" + field, "engine": "0", "instance": host},
                        "values": [[1000 + i * 5, str(value)] for i, value in enumerate(values)],
                    }
                    for host in ["other:8000", target.address]
                    for field, values in [
                        ("num_requests_running", [1] * 25),
                        ("generation_tokens_total", range(25)),
                    ]
                ]
            }
        }

    monkeypatch.setattr(dp, "read_json", query)
    monkeypatch.setattr(dp.time, "time", lambda: 1121)
    registry = client.CollectorRegistry()
    probe = dp.RunDiagnostics(run, "observer-a", tmp_path, [target], "http://prom")
    registry.register(probe)
    probe.refresh()
    text = client.generate_latest(registry).decode()
    assert (
        "perf_benchmark_inference_dp_running{" in text and 'engine_instance="worker:8000"' in text
    )
    assert "other:8000" not in text and "scheduler_exception_total" not in text
    assert "generation_stalled" not in text
    monkeypatch.setattr(dp.time, "time", lambda: 1220)
    assert b"dp_running" not in client.generate_latest(registry)


@pytest.mark.parametrize("invalid", [0, -1, True, "2", 1.2])
def test_invalid_engine_count_is_rejected(invalid):
    from perf_benchmark.core.observation import ObservationSettings

    with pytest.raises(ValueError, match="dp_size"):
        ObservationSettings.parse(
            {
                "discovery_dir": "targets",
                "targets": {
                    "engines": [
                        {"address": "worker:8000", "service_name": "inference", "dp_size": invalid}
                    ]
                },
            }
        )


async def test_live_run_exports_dp_metrics_from_its_own_registration(
    tmp_path, stage_context, monkeypatch
):
    import asyncio
    import time
    from aiohttp import ClientSession, web
    from aiohttp.test_utils import TestServer

    pytest.importorskip("opentelemetry.sdk")
    pytest.importorskip("prometheus_client")
    pytest.importorskip("psutil")
    from perf_benchmark.core.models import Run
    from perf_benchmark.core.observation import ObservationSettings
    from perf_benchmark.pipeline.results.saver import SaverRuntime
    from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
    from perf_benchmark.runtime.observation import ObservationRuntime

    run = Run(name="run-diagnostics")
    saver = {"path": str(tmp_path / "run.db")}
    sink = await SaverRuntime.create(SQLiteSaver(saver), run, stage_context("saver", run=run))
    folder = tmp_path / "targets"
    settings = ObservationSettings.parse(
        {
            "enabled": True,
            "discovery_dir": str(folder),
            "targets": {
                "engines": [{"address": "worker:8000", "service_name": "inference", "dp_size": 2}]
            },
        }
    )
    runtime = ObservationRuntime(settings)
    seen = []

    async def query(request):
        seen.append(request.query["query"])
        now = int(time.time())
        rows = [
            {
                "metric": {"instance": "worker:8000", "engine": rank, "__name__": "vllm:" + field},
                "values": [[now - 120 + 5 * i, str(value)] for i, value in enumerate(values)],
            }
            for rank in ("0", "1")
            for field, values in [
                ("num_requests_running", [1] * 25),
                ("generation_tokens_total", range(25) if rank == "0" else [1] * 25),
            ]
        ]
        return web.json_response(
            {"status": "success", "data": {"resultType": "matrix", "result": rows}}
        )

    app = web.Application()
    app.router.add_get("/api/v1/query", query)
    try:
        async with TestServer(app) as server, ClientSession() as client:
            monkeypatch.setenv("PERF_OBSERVATION_PROMETHEUS_URL", str(server.make_url("/")))
            await runtime.start(sink, {"plugin": "sqlite", "settings": saver}, run)
            async with asyncio.timeout(6):
                while True:
                    async with client.get(f"http://127.0.0.1:{runtime.port}/metrics") as response:
                        text = await response.text()
                    if "perf_benchmark_inference_partial_stall{" in text:
                        break
                    await asyncio.sleep(0.05)
            assert all(
                f'benchmark_run_id="{run.id}"' in q
                and f'observer_id="{runtime.registration.identity}"' in q
                for q in seen
            )
            assert (
                'perf_benchmark_inference_partial_stall{dp_rank="",engine_instance="worker:8000",framework="vllm"} 1.0'
                in text
            )
            assert (
                'perf_benchmark_inference_dp_stalled{dp_rank="1",engine_instance="worker:8000",framework="vllm"} 1.0'
                in text
            )
            await sink.finalize(run)
    finally:
        await runtime.close()
        await sink.close()
    assert not list(folder.glob("*.engines.json"))
