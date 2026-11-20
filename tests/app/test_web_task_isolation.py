"""Two submissions of one scenario keep independent identities through deletion."""
import asyncio
from datetime import datetime
import sys
from uuid import UUID

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import yaml

from perf_benchmark.app.results import create_app
from perf_benchmark.app import task_records
from perf_benchmark.app.control import _open_job_log
from perf_benchmark.app.task_retention import cleanup_tasks, task_lease
from perf_benchmark.plugins.saver.sqlite.archive import read_info


def test_same_prefix_extends_display_name_without_reusing_directory(tmp_path, monkeypatch):
    ids = iter(UUID(hex=value) for value in ("a" * 32, "a" * 8 + "b" * 24))
    monkeypatch.setattr(task_records, "uuid4", lambda: next(ids))
    config = tmp_path / "baseline.yaml"
    config.write_text("name: 基线\n")
    for expected in ("aaaaaaaa", "aaaaaaaab"):
        record, lease, _, stream = task_records.register(tmp_path, config.name, config, _open_job_log, ())
        try:
            assert record["name"].endswith(" · " + expected)
            assert record["scenario_name"] == "基线"
            assert task_records.read_record(tmp_path / "runs" / record["id"]) == record
        finally:
            stream.close()
            lease.__exit__(None, None, None)


async def test_same_scenario_cleanup_and_delete_preserve_other_task(tmp_path, monkeypatch):
    # The real CLI children must seal here even if a separate workbench is benchmarking.
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    configs, root = tmp_path / "configs", tmp_path / "results"
    configs.mkdir()
    root.mkdir()
    source = tmp_path / "openqa.jsonl"
    source.write_text('{"question":"hi","chatgpt_answers":["ok"],"input_tokens":1,"output_tokens":1}\n')
    model = web.Application()

    async def completion(_request):
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                                  "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    model.router.add_post("/v1/chat/completions", completion)
    async with TestServer(model) as target:
        config = {"name": "OpenQA 基线", "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "json", "split": "train", "data_files": str(source)}},
            "normalization": {"plugin": "openqa"}, "selector": {"plugin": "all"},
            "executor": {"plugin": "openai-chat", "settings": {"base_url": str(target.make_url("/")).rstrip("/"),
                         "model": "fixture", "max_tokens": 1, "stream": False}},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {"max_concurrency": 1}},
            "metrics": {"plugin": "standard"}, "saver": {"plugin": "sqlite", "settings": {"path": "results/agentx-replay.sqlite"}},
            "exporter": {"plugins": [{"plugin": "html", "settings": {"output": "results/agentx-replay.html"}}]}}}
        scenario = configs / "same.yaml"
        template = yaml.safe_dump(config).encode()
        scenario.write_bytes(template)
        ids, names = [], []
        async with TestClient(TestServer(create_app(root, config_root=configs))) as client:
            for _ in range(2):
                response = await client.post("/api/control/start", json={"config": "same.yaml"})
                assert response.status == 200
                task = (await response.json())["id"]
                ids.append(task)
                endpoint = "/api/runs/" + task
                assert (await client.get(endpoint)).status == 200
                assert (await client.post("/api/control/delete", json={"id": task})).status == 409
                async with asyncio.timeout(45):
                    while True:
                        jobs = (await (await client.get("/api/control/jobs")).json())["jobs"]
                        if next(job for job in jobs if job["id"] == task)["process_state"] == "exited":
                            break
                        await asyncio.sleep(.1)
                detail = (await (await client.get(endpoint)).json())["items"][0]
                assert detail["status"] == "succeeded" and detail["id"] == detail["run_id"] == task
                assert detail["results_ready"] and detail["report_available"]
                names.append(detail["name"])
        assert ids[0] != ids[1] and names[0] != names[1]
        assert all(n.startswith("OpenQA 基线 · ") and i[4:12] in n for n, i in zip(names, ids))
        assert scenario.read_bytes() == template
        configured_dir = configs / "results"
        assert not configured_dir.exists()
        cli = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "perf_benchmark", "run", str(scenario),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, stderr = await cli.communicate()
        assert cli.returncode == 0, stderr.decode()
        assert (configured_dir / "agentx-replay.sqlite").is_file()
        assert (configured_dir / "agentx-replay.html").is_file()
        assert scenario.read_bytes() == template
    first, other = [root / "runs" / key for key in ids]
    files = ("task.json", "task.log", "results.sqlite", "report.html",
             "results.sqlite.archive/details", "results.sqlite.archive/summary/artifact_info.parquet")
    assert all((directory / item).exists() for directory in (first, other) for item in files)
    cutoff = datetime.fromisoformat(read_info(first / "results.sqlite.archive")["detail_expires_at"])
    outcomes = {row["id"]: row["state"] for row in await asyncio.to_thread(cleanup_tasks, root, now=cutoff)}
    assert outcomes == {ids[0]: "detail_expired", ids[1]: "retained"}
    assert not any((first / p).exists() for p in ("task.log", "results.sqlite", "results.sqlite.archive/details"))
    async with (TestClient(TestServer(create_app(root, config_root=configs))) as client,
                TestClient(TestServer(create_app(root))) as readonly):
        assert {r["id"] for r in (await (await client.get("/api/runs")).json())["items"]} == set(ids)
        assert (await (await readonly.get("/api/runs")).json())["total"] == 2
        url = "/api/runs/" + ids[0]
        assert (await (await client.get(url)).json())["items"][0]["detail_state"] == "expired"
        assert (await client.get(url + "/report.html")).status == 200
        with task_lease(root, ids[0]):
            assert (await client.post("/api/control/delete", json={"id": ids[0]})).status == 409
        assert (await client.post("/api/control/delete", json={"id": ids[0]})).status == 200
        assert not first.exists() and (await client.get(url)).status == 404
        assert [r["id"] for r in (await (await client.get("/api/runs")).json())["items"]] == [ids[1]]
        assert (await readonly.get(url)).status == 404
        assert (await (await readonly.get("/api/runs")).json())["total"] == 1
        assert all((other / p).exists() for p in files)
        for endpoint in ("", "/requests", "/report.html", "/task.log"):
            assert (await client.get("/api/runs/" + ids[1] + endpoint)).status == 200
