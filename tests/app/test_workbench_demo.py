"""Explicit UI mocks stay isolated and preserve the public result-reader contract."""

import json

from aiohttp.test_utils import TestClient, TestServer

from benchmarks.workbench_demo import create_demo_app


async def test_demo_results_monitoring_scenarios_and_retention(tmp_path):
    async with TestClient(TestServer(await create_demo_app(tmp_path, 8097))) as client:
        demo = await (await client.get("/api/demo")).json()
        assert demo["synthetic"] is True and len(demo["runs"]) == 6
        runs = await (await client.get("/api/runs")).json()
        assert runs["total"] == 6
        assert runs["counts"] == {"active": 1, "history": 5, "total": 6}
        lifecycle = "/api/runs/demo-lifecycle"
        listed = next(row for row in runs["items"] if row["id"] == "demo-lifecycle")
        detail = (await (await client.get(lifecycle)).json())["items"][0]
        assert listed["status"] == detail["status"] == "running"
        assert detail["finished_at"] is None
        states = await (await client.get(lifecycle + "/trials")).json()
        assert [row["status"] for row in states["items"]] == ["succeeded", "running", "pending"]
        assert [row["turn_count"] for row in states["items"]] == [96, 32, 0]
        assert states["items"][1]["finished_at"] is None
        assert states["items"][2]["started_at"] is None
        pending = await (await client.get(lifecycle + "/metrics?trial=demo-lifecycle:c16")).json()
        assert pending["items"] == []
        active = await (await client.get(lifecycle + "/metrics?trial=demo-lifecycle:c8")).json()
        assert active["state"] == "in_progress"
        series = await (await client.get(lifecycle + "/series?trial=demo-lifecycle:c8&metric=actual_in_flight_concurrency&statistics=value")).json()
        assert series["items"]
        requests = await (await client.get(lifecycle + "/requests?limit=1000")).json()
        assert requests["total"] == 128
        assert all(row["trial_id"] != "demo-lifecycle:c16" for row in requests["items"])
        active_requests = await (await client.get(lifecycle + "/requests?trial=demo-lifecycle:c8")).json()
        assert active_requests["total"] == 32
        assert {row["trial_id"] for row in active_requests["items"]} == {"demo-lifecycle:c8"}
        pending_requests = await (await client.get(lifecycle + "/requests?trial=demo-lifecycle:c16")).json()
        assert pending_requests["total"] == 0
        snapshot = await (await client.get(lifecycle + "/stages")).json()
        stages = snapshot["items"]
        scheduler = next(row for row in stages if row["stage"] == "scheduler")
        assert scheduler["status"] == "started" and scheduler["duration_s"] is None
        assert snapshot["observed_at_ms"] >= scheduler["start_ms"]
        assert next(row for row in stages if row["stage"] == "exporter")["status"] == "not_started"
        pending_monitor = await (await client.get(lifecycle + "/monitor?trial=demo-lifecycle:c16")).json()
        assert pending_monitor["items"] == []
        active_monitor = await (await client.get(lifecycle + "/monitor?trial=demo-lifecycle:c8")).json()
        assert active_monitor["items"]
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
