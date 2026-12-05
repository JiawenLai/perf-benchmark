"""Synthetic browser data exercises production storage without historical evidence."""

import importlib
import json
from argparse import Namespace
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app import workbench_presets
from perf_benchmark.app.results import create_app
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver, archive


async def test_browser_fixture_has_real_pages_metrics_windows_and_series(tmp_path):
    fixture = importlib.import_module("benchmarks.workbench_fixture")
    root = tmp_path / "browser"
    manifest = await fixture.build_browser_fixture(root)
    assert manifest["kind"] == "synthetic-browser-fixture"
    assert manifest["seed"] == 1
    assert manifest["turns"] == 64
    assert manifest["attempts"] == 72
    assert manifest["turn_statuses"] == {"succeeded": 48, "failed": 8, "cancelled": 8}
    path = root / "edges-64" / "results.db"
    info = archive.read_info(archive.archive_path(path), verify=True, verify_details=True)
    assert info["finished_at"] == fixture.FINISHED_AT
    assert datetime.fromisoformat(info["detail_expires_at"]) == (
        datetime.fromisoformat(fixture.FINISHED_AT) + timedelta(days=7)
    )
    with fixture.browser_fixture_environment(root):
        reader = SQLiteSaver.open_reader(str(path))
        assert reader.request_page("edges-64", scope="attempt", limit=1000)["total"] == 72
        assert tuple(reader.iter_summary_records("edges-64")) == tuple(
            SQLiteResultReader(path).iter_summary_records("edges-64")
        )
        async with TestClient(TestServer(create_app(root))) as client:

            async def get(operation, query=""):
                response = await client.get(f"/api/runs/edges-64{operation}{query}")
                assert response.status == 200
                return await response.json()

            requests = await get("/requests", "?from=0&to=now&page_size=12")
            assert requests["total"] == 64
            assert len(requests["items"]) == 12
            assert len((await get("/requests", "?offset=50"))["items"]) == 14
            failed = await get("/requests", "?status=failed")
            assert failed["total"] == 8
            assert all(row["status"] == "failed" for row in failed["items"])
            attempts = await get("/attempts", "?turn_id=edges-64%3Atrial%3Aturn-6-0")
            assert attempts["total"] == 2
            assert [row["status"] for row in attempts["items"]] == ["failed", "succeeded"]
            first = await get("/requests", "?turn_id=edges-64%3Atrial%3Aturn-0-0")
            assert first["total"] == 1
            trials = await get("/trials")
            assert trials["items"][0]["trial_id"] == "edges-64:trial"
            assert trials["items"][0]["load_profile"]["target_concurrency"] == 1000
            windows = await get("/windows")
            assert {"overall", "last30s"} <= {row["window"] for row in windows["items"]}
            for window in ("overall", "last30s"):
                for scope in ("", "&trial=edges-64%3Atrial"):
                    data = await get("/metrics", f"?window={window}{scope}")
                    points = data["items"]
                    ttft = next(
                        row
                        for row in points
                        if row["metric"] == "ttft" and row["statistic"] == "p99"
                    )
                    assert ttft["availability"] == "available"
                    assert ttft["source"] == "protocol_output_event"
                    assert ttft["value"] > 0
                    assert any(
                        row["metric"] == "workload_rps" and row["availability"] == "available"
                        for row in points
                    )
                    statistics = await get("/statistics", f"?window={window}{scope}&view=means")
                    assert statistics["items"]
            series = await get("/series", "?metric=ttft&statistics=p99&from=0&to=now")
            points = [row for row in series["items"] if isinstance(row.get("value"), (int, float))]
            assert points
            assert min(row["time"] for row in points) == int(
                datetime.fromisoformat("2026-09-28T23:59:59+00:00").timestamp() * 1000
            )


async def test_browser_fixture_is_repeatable_and_never_recreates_historical_data(tmp_path):
    fixture = importlib.import_module("benchmarks.workbench_fixture")
    roots = [tmp_path / "first", tmp_path / "second"]
    manifests = [await fixture.build_browser_fixture(root) for root in roots]
    assert manifests[0] == manifests[1]
    for root in roots:
        assert json.loads((root / "browser-fixture.json").read_text()) == manifests[0]
        assert not (root / "frozen-inventory.json").exists()
        assert not (root / "varied-100000").exists()
        assert not (root / "standard-1000000").exists()
        with pytest.raises(FileExistsError):
            await fixture.build_browser_fixture(root)
        path = root / "edges-64" / "results.db"
        with fixture.browser_fixture_environment(root):
            assert len(SQLiteSaver.open_reader(str(path)).request_page("edges-64")["items"]) == 50
        with patch.object(
            archive,
            "utc_now",
            return_value=datetime.fromisoformat(fixture.FINISHED_AT) + timedelta(days=7),
        ):
            with pytest.raises(ValueError, match="detail_expired"):
                SQLiteSaver.open_reader(str(path)).request_page("edges-64")


def test_browser_and_frozen_server_modes_are_explicit_and_exclusive(tmp_path):
    server = importlib.import_module("benchmarks.workbench_server")
    assert server.parse_args(["--browser-fixture"]).browser_fixture is True
    assert server.parse_args(["--root", str(tmp_path)]).root == tmp_path
    with pytest.raises(SystemExit):
        server.parse_args([])
    with pytest.raises(SystemExit):
        server.parse_args(["--root", str(tmp_path), "--browser-fixture"])
    with pytest.raises(FileNotFoundError):
        server.validate_frozen_root(tmp_path)
    assert list(tmp_path.iterdir()) == []
    (tmp_path / "frozen-inventory.json").write_text("{}")
    server.validate_frozen_root(tmp_path)
    (tmp_path / "changed.db").write_bytes(b"changed frozen input")
    with pytest.raises(AssertionError):
        server.validate_frozen_root(tmp_path)


def test_browser_server_cleans_files_and_restores_clocks(monkeypatch):
    fixture = importlib.import_module("benchmarks.workbench_fixture")
    server = importlib.import_module("benchmarks.workbench_server")
    original_now = archive.utc_now
    original_work = workbench_presets.WORK
    original_times = {
        module: module.time
        for module in (fixture.projections, fixture.observation, fixture.monitor)
    }
    roots = []

    def app(root, **kwargs):
        roots.append(root)
        return web.Application()

    def serve(app, **kwargs):
        assert archive.utc_now() == fixture.REFERENCE_NOW
        assert workbench_presets.WORK == roots[-1].parent
        assert (workbench_presets.WORK / "configs" / "run.yaml").is_file()
        assert (roots[0] / "browser-fixture.json").is_file()
        reader = SQLiteSaver.open_reader(str(roots[0] / "edges-64" / "results.db"))
        assert reader.request_page("edges-64")["total"] == 64

    monkeypatch.setattr(server, "parse_args", lambda: Namespace(browser_fixture=True, port=8089))
    monkeypatch.setattr(server, "create_app", app)
    monkeypatch.setattr(server.web, "run_app", serve)
    server.main()
    assert roots
    assert not roots[0].parent.exists()
    assert not roots[-1].parent.exists()
    assert workbench_presets.WORK == original_work
    assert archive.utc_now is original_now
    assert all(module.time is original for module, original in original_times.items())


def test_frozen_server_keeps_real_clock_and_does_not_generate_data(tmp_path, monkeypatch):
    fixture = importlib.import_module("benchmarks.workbench_fixture")
    server = importlib.import_module("benchmarks.workbench_server")
    (tmp_path / "frozen-inventory.json").write_text("{}")
    original_now = archive.utc_now

    def reject_fixture_environment(root):
        pytest.fail("frozen datasets must not enter the synthetic fixture environment")

    def serve(app, **kwargs):
        assert archive.utc_now is original_now
        assert sorted(path.name for path in tmp_path.iterdir()) == ["frozen-inventory.json"]

    monkeypatch.setattr(
        server, "parse_args", lambda: Namespace(browser_fixture=False, root=tmp_path, port=8089)
    )
    monkeypatch.setattr(server, "create_app", lambda root, **kwargs: web.Application())
    monkeypatch.setattr(server.web, "run_app", serve)
    monkeypatch.setattr(fixture, "browser_fixture_environment", reject_fixture_environment)
    server.main()
    assert archive.utc_now is original_now
