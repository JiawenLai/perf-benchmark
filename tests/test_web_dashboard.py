from __future__ import annotations

import json
import asyncio
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.application.web_dashboard import WebRunManager, create_web_app
from perf_benchmark.application.run_control import RunControlState
from perf_benchmark.application.workload_preparer import PreparationIntent


def _config(tmp_path: Path) -> dict[str, object]:
    return {
        "benchmark": {
            "fact_store": {"database": str(tmp_path / "results.db")},
        },
        "activations": [
            {
                "name": "corpus",
                "plugin": "builtin/jsonl-dataset",
                "config": {
                    "path": str(tmp_path / "data.jsonl"),
                    "profile": "openqa",
                    "work_dir": str(tmp_path / "work"),
                },
            },
            {
                "name": "selection",
                "plugin": "builtin/selection",
            },
            {
                "name": "load",
                "plugin": "builtin/fixed-concurrency",
                "config": {"concurrency": 1, "measured_candidates_count": 1},
            },
            {
                "name": "api",
                "plugin": "builtin/openai-chat",
                "config": {"base_url": "http://127.0.0.1:9", "model": "model"},
            },
        ],
    }


def test_web_run_id_can_be_fixed_before_preparation() -> None:
    intent = PreparationIntent("config", run_id="web-run")

    assert intent.run_id == "web-run"


@pytest.mark.asyncio
async def test_web_api_serves_dashboard_catalog_and_validates_runs(tmp_path: Path) -> None:
    app = create_web_app(WebRunManager(tmp_path / "state"))
    async with TestClient(TestServer(app)) as client:
        index = await client.get("/")
        assert index.status == 200
        assert "Run dashboard" in await index.text()

        catalog = await (await client.get("/api/catalog")).json()
        assert "openqa" in catalog["profiles"]
        assert "gsm8k" in catalog["presets"]
        assert "builtin/openai-chat" in catalog["protocols"]
        assert catalog["runtimes"] == ["python"]
        assert "html" in catalog["result_plugins"]["exporters"]

        invalid = await client.post("/api/runs", json={"runtime": "go", "config": {}})
        assert invalid.status == 400
        assert "Runtime Adapter" in (await invalid.json())["error"]


@pytest.mark.asyncio
async def test_web_manager_starts_an_independent_worker_with_canonical_run_id(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data.jsonl"
    data.write_text(json.dumps({"question": "hello"}) + "\n", encoding="utf-8")

    class Supervisor:
        def __init__(self) -> None:
            self.command = ()

        async def start(self, run_id, command, *, env=None):
            self.command = tuple(map(str, command))

        async def wait(self, run_id):
            return 0

    supervisor = Supervisor()
    manager = WebRunManager(tmp_path / "state", supervisor=supervisor)
    record = await manager.create({"runtime": "python", "config": _config(tmp_path)})

    assert record.state == "running"
    assert "perf_benchmark.cli.web_worker" in supervisor.command
    assert supervisor.command[supervisor.command.index("--run-id") + 1] == record.run_id
    assert record.database == (tmp_path / "results.db").resolve()


@pytest.mark.asyncio
async def test_web_manager_cancellation_uses_shared_run_control(tmp_path: Path) -> None:
    data = tmp_path / "data.jsonl"
    data.write_text(json.dumps({"question": "hello"}) + "\n", encoding="utf-8")
    started = asyncio.Event()
    release = asyncio.Event()
    cancelled = asyncio.Event()

    class Supervisor:
        async def start(self, _run_id, _command, *, env=None):
            started.set()

        async def wait(self, _run_id):
            await release.wait()
            return 0

        async def cancel(self, _run_id):
            cancelled.set()
            release.set()
            return -15

    manager = WebRunManager(tmp_path / "state", supervisor=Supervisor())
    create_task = asyncio.create_task(
        manager.create({"runtime": "python", "config": _config(tmp_path)})
    )
    await started.wait()
    record = await create_task
    cancelled_record = await manager.cancel(record.run_id)

    assert cancelled_record.state == RunControlState.CANCELLED
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_web_definition_resolves_relative_paths_from_state_root(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "data.jsonl").write_text("", encoding="utf-8")

    class Supervisor:
        async def start(self, _run_id, _command, *, env=None):
            return None

        async def wait(self, _run_id):
            return 0

    raw = _config(tmp_path)
    raw["benchmark"]["fact_store"]["database"] = "results.db"
    raw["activations"][0]["config"] = {
        "path": "data.jsonl",
        "profile": "openqa",
        "work_dir": "work",
    }
    record = await WebRunManager(state, supervisor=Supervisor()).create(
        {"runtime": "python", "config": raw}
    )

    assert record.database == (state / "results.db").resolve()
    persisted = json.loads((state / f"{record.run_id}.config.json").read_text(encoding="utf-8"))
    assert persisted["definition"]["activations"][0]["config"]["path"] == str(
        (state / "data.jsonl").resolve()
    )


def test_web_manager_restores_historical_runs(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    run_id = "historical-run"
    definition = _config(tmp_path)
    (state / f"{run_id}.config.json").write_text(
        json.dumps({"definition": definition, "runtime": {}}), encoding="utf-8"
    )
    (state / f"{run_id}.status.json").write_text(
        json.dumps({"state": "completed"}), encoding="utf-8"
    )

    record = WebRunManager(state).get(run_id)

    assert record.state == "completed"
    assert record.database == (tmp_path / "results.db").resolve()


def test_npx_package_starts_the_python_web_command() -> None:
    root = Path(__file__).parents[1]
    package = json.loads((root / "web/package.json").read_text(encoding="utf-8"))
    script = (root / "web/bin/perf-benchmark-web-app.js").read_text(encoding="utf-8")

    assert package["bin"]["perf-benchmark-web-app"] == "bin/perf-benchmark-web-app.js"
    assert '["-m", "perf_benchmark", "web"' in script
