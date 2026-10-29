"""Explicit UI mocks stay isolated and preserve the public result-reader contract."""

import json

from aiohttp.test_utils import TestClient, TestServer

from benchmarks.workbench_demo import create_demo_app


async def test_demo_results_monitoring_scenarios_and_retention(tmp_path):
    async with TestClient(TestServer(await create_demo_app(tmp_path, 8097))) as client:
        demo = await (await client.get("/api/demo")).json()
        assert demo["synthetic"] is True and len(demo["runs"]) == 5
        runs = await (await client.get("/api/runs")).json()
        assert runs["total"] == 5
        baseline = "/api/runs/demo-baseline"
        trials = await (await client.get(baseline + "/trials")).json()
        assert [row["ordinal"] for row in trials["items"]] == [0, 1, 2]
        metrics = await (await client.get(baseline + "/metrics")).json()
        assert {row["scope"] for row in metrics["items"]} == {"trial"}
        assert all(row["value"] > 0 for row in metrics["items"] if row["metric"] == "ttft" and row["availability"] == "available")
        requests = await (await client.get("/api/runs/demo-errors/requests?limit=1000")).json()
        assert {row["status"] for row in requests["items"]} == {"succeeded", "failed", "cancelled"}
        attempts = await (await client.get("/api/runs/demo-errors/attempts?turn_id=demo-errors:c8:turn-5")).json()
        assert [row["attempt"] for row in attempts["items"]] == [1, 2]
        assert (await client.get("/api/runs/demo-expired/requests")).status == 410
        assert (await client.get("/api/runs/demo-expired/metrics")).status == 200
        response = await client.post("/api/demo/scenario", json={"scenario": "gaps"})
        assert response.status == 200
        monitor = await (await client.get(baseline + "/monitor?trial=demo-baseline:c4")).json()
        assert monitor["synthetic"] is True
        series = monitor["items"][0]["series"][0]
        assert series["value"] is None
        assert any(p["value"] is None and p["availability"] == "unavailable" for p in series["points"])
        assert any(p["value"] is not None for p in series["points"])
        for scenario, expected in (("empty", 200), ("error", 503), ("full", 200)):
            await client.post("/api/demo/scenario", json={"scenario": scenario})
            response = await client.get("/api/runs")
            assert response.status == expected
            if scenario == "empty":
                assert (await response.json())["total"] == 0
        assert (await client.post("/api/demo/scenario", json={"scenario": "invalid"})).status == 400
        index = await (await client.get("/")).text()
        assert 'data-workbench-demo="true"' in index
        configs = await (await client.get("/api/control/configs")).json()
        assert len(configs["configs"]) == 3
        assert not (tmp_path.parent / "results").exists()
        assert "synthetic" in json.dumps(demo)
