"""Run the real CLI against a loopback gateway and two mock vLLM exporters."""

import asyncio
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import yaml

from perf_benchmark.app.results import create_app
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = runpy.run_path(str(ROOT / "tests/e2e/test_prefix_cache_warmup.py"))
ROUTE = (("prefill-a", "0"), ("prefill-a", "1"), ("prefill-b", "0"), ("prefill-b", "0"))
LOCAL_HITS = {("prefill-a", "0"): 4, ("prefill-a", "1"): 2, ("prefill-b", "0"): 1}


def counter_lines(family, series):
    for index, role in enumerate(("queries", "hits")):
        metric = f"vllm:{family}_{role}"
        yield f"# TYPE {metric} counter\n"
        for engine, tokens in series.items():
            yield f'{metric}_total{{model_name="mock",engine="{engine}"}} {tokens[index]}\n'


async def check_run(directory, *, warmup, fault=None):
    directory.mkdir()
    dataset, config_path, database = (directory / name for name in ("input.jsonl", "run.yaml", "run.sqlite"))
    FIXTURE["_dataset"](dataset)
    rows = [json.loads(line) for line in dataset.read_text().splitlines()]
    rows.extend({**row, "id": f"extra-{index}"} for index, row in enumerate(tuple(rows)))
    dataset.write_text("".join(json.dumps(row) + "\n" for row in rows))

    local = {"prefill-a": {"0": [100, 30], "1": [50, 10]}, "prefill-b": {"0": [200, 120]}}
    external = {"prefill-a": {"0": [1000, 500], "1": [0, 0]}}
    if fault in {"reset", "rank-set"}:
        external["prefill-b"] = {"0": [30, 10]}
    scrapes = {target: [] for target in local}
    completed_routes = []
    implicit_scrapes = []

    def exporter(target):
        async def metrics(request):
            scrapes[target].append(len(completed_routes))
            assert request.headers.get("Authorization") is None
            series = local[target]
            if target == "prefill-b" and len(scrapes[target]) == 2:
                if fault == "503":
                    return web.Response(status=503)
                if fault == "reset":
                    series = {"0": [1, 0]}
                if fault == "rank-set":
                    series = {**series, "1": [1, 0]}
            text = "".join(counter_lines("prefix_cache", series))
            if target in external:
                text += "".join(counter_lines("external_prefix_cache", external[target]))
            return web.Response(text=text)

        app = web.Application()
        app.router.add_get("/metrics", metrics)
        return TestServer(app)

    async def models(_request):
        return web.json_response({"data": [{"id": "mock"}]})

    async def implicit_metrics(_request):
        implicit_scrapes.append(len(completed_routes))
        return web.Response(status=500)

    async def complete(request):
        assert request.headers.get("Authorization") == "Bearer mock-only-key"
        assert (await request.json())["model"] == "mock"
        target, engine = ROUTE[len(completed_routes) % len(ROUTE)]
        queries, hits = local[target][engine]
        local[target][engine] = [queries + 5, hits + LOCAL_HITS[target, engine]]
        if (target, engine) == ("prefill-a", "0"):
            queries, hits = external[target][engine]
            external[target][engine] = [queries + 1, hits + 1]
        if target == "prefill-b" and target in external:
            queries, hits = external[target][engine]
            external[target][engine] = [queries + 2, hits + 1]
        completed_routes.append((target, engine))
        return web.Response(headers={"Content-Type": "text/event-stream"}, body=(
            b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
            b'data: [DONE]\n\n'
        ))

    gateway = web.Application()
    gateway.router.add_get("/v1/models", models)
    gateway.router.add_get("/metrics", implicit_metrics)
    gateway.router.add_post("/v1/chat/completions", complete)
    async with AsyncExitStack() as servers:
        model = await servers.enter_async_context(TestServer(gateway))
        endpoints = {target: await servers.enter_async_context(exporter(target)) for target in local}
        assert len({model.port, *(server.port for server in endpoints.values())}) == 3
        config = FIXTURE["_config"](dataset, str(model.make_url("")).rstrip("/"), database, warmup or None)
        config["pipeline"]["selector"]["settings"]["limit"] = len(rows)
        config["pipeline"]["scheduler"]["settings"]["stop"]["session_count"] = len(rows)
        config["pipeline"]["executor"]["settings"]["api_keys"] = [{"env": "PREFIX_MOCK_KEY"}]
        config.setdefault("application", {})["prefix_cache"] = {
            "targets": [{"name": name, "url": str(server.make_url("/metrics"))} for name, server in endpoints.items()],
            "timeout_seconds": 2,
        }
        config_path.write_text(yaml.safe_dump(config))
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "perf_benchmark", "run", str(config_path), cwd=ROOT,
            env={**os.environ, "XDG_CACHE_HOME": str(directory / "cache"), "PREFIX_MOCK_KEY": "mock-only-key"},
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(child.communicate(), 60)
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()
        assert child.returncode == 0, stderr.decode(errors="replace")[-4000:]
        run = json.loads(stdout.decode().splitlines()[-1])

    run_id = run["run_id"]
    assert run["status"] == "succeeded"
    assert not implicit_scrapes
    assert len(completed_routes) == warmup + 4
    assert scrapes["prefill-a"] == scrapes["prefill-b"] == [warmup, warmup + 4]

    sqlite = SQLiteResultReader(database)
    parquet = SummaryReader(archive.archive_path(database))
    trial = sqlite.trials(run_id, include_diagnostics=True)[0]
    trial_id = trial["trial_id"]
    assert trial["status"] == "succeeded"
    page = sqlite.request_page(run_id, trial_id=trial_id)
    assert page["total"] == 4 and all(row["status"] == "succeeded" for row in page["items"])
    result = trial["diagnostics"]["prefix_cache"]
    assert result["source"] == "vllm_prometheus"
    assert result == parquet.trials(run_id, include_diagnostics=True)[0]["diagnostics"]["prefix_cache"]
    async with TestClient(TestServer(create_app(directory))) as client:
        response = await client.get(f"/api/runs/{run_id}/evidence")
        assert response.status == 200
        assert (await response.json())["trials"][0]["prefix_cache"] == result

    assert result["coverage"] == {
        "local": {"observed": 1 if fault else 2, "expected": 2},
        "external": {"observed": len(external), "expected": 2},
    }
    first, second = result["targets"]
    assert first["name"] == "prefill-a" and second["name"] == "prefill-b"
    assert [(row["engine"], row["query_tokens"], row["hit_tokens"], row["hit_rate"])
            for row in first["local"]["series"]] == [("0", 5, 4, 0.8), ("1", 5, 2, 0.4)]
    assert [(row["engine"], row["query_tokens"], row["hit_tokens"], row["hit_rate"])
            for row in first["external"]["series"]] == [("0", 1, 1, 1.0), ("1", 0, 0, None)]
    if fault:
        reason = {
            "503": "prefix_cache_metrics_http_failed",
            "reset": "prefix_cache_counter_reset",
            "rank-set": "prefix_cache_series_mismatch",
        }[fault]
        assert second["local"] == {"reason": reason, "series": []}
    else:
        assert second["local"]["series"] == [
            {"model_name": "mock", "engine": "0", "query_tokens": 10, "hit_tokens": 2, "hit_rate": 0.2},
        ]
    if "prefill-b" in external:
        assert second["external"] == {"reason": None, "series": [
            {"model_name": "mock", "engine": "0", "query_tokens": 4, "hit_tokens": 2, "hit_rate": 0.5},
        ]}
    elif fault == "503":
        assert second["external"] == {"reason": "prefix_cache_metrics_http_failed", "series": []}
    else:
        assert second["external"] == {"reason": "prefix_cache_counters_missing", "series": []}

    overall = {}
    for reader in (sqlite, parquet):
        points = reader.metric_points(run_id, scope="trial", scope_id=trial_id, window="overall")
        for metric, value in (("query_tokens", 20), ("hit_tokens", 8), ("hit_rate", 0.4)):
            point = points[f"prefix_cache_{metric}"]
            if fault:
                assert point["availability"] == "unavailable"
                assert point["unavailable_reason"] == "prefix_cache_partial_target_coverage"
                assert point["statistics"]["value"] is None
            else:
                assert point["availability"] == "available" and point["statistics"]["value"] == value
            overall[metric] = point["statistics"]["value"]
    return {"case": directory.name, "run_status": run["status"], "warmup": warmup, "formal_turns": page["total"],
            "scrapes_at_gateway_request_count": scrapes, "coverage": result["coverage"], "overall": overall,
            "targets": result["targets"], "sqlite_parquet_evidence_equal": True}


async def main():
    with TemporaryDirectory(prefix="prefix-cache-multinode-mock-") as temporary:
        directory = Path(temporary)
        for case, warmup, fault in (
            ("all-targets-with-warmup", 2, None),
            ("second-target-end-503", 0, "503"),
            ("second-target-local-counter-reset", 0, "reset"),
            ("second-target-local-rank-set-change", 0, "rank-set"),
        ):
            print(json.dumps(await check_run(directory / case, warmup=warmup, fault=fault)), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
