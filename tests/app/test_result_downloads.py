import asyncio
from copy import deepcopy
import csv
from datetime import datetime, timezone
import io
import os

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest
import yaml

from perf_benchmark.app import main, task_records, task_retention
from perf_benchmark.app.launch_record import LAUNCH_FILE
from perf_benchmark.app.results import create_app
from perf_benchmark.app.workbench_presets import API_KEY, KEY_ENV
from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.contracts.results import MetricPoint
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.scheduler.turn_closed_loop import validate as validate_closed_loop
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path, cleanup
from tests.observation.test_results_service import BASE, iso, store as store


def test_catalog_never_scans_private_inspection_files(tmp_path):
    from perf_benchmark.app.results.service import Catalog

    private = tmp_path / "runs" / ("run-" + "a" * 32) / "response-bodies"
    (private / "review").mkdir(parents=True)
    (private / "index.sqlite").touch()
    (private / "review" / "answer.txt").touch()
    catalog = Catalog(tmp_path)
    assert list(catalog._files()) == []
    catalog.refresh()
    assert catalog.errors == ()


@pytest.mark.parametrize("inspect", [False, True])
async def test_managed_launch_yaml_replays_with_relative_inputs_and_saved_credentials(
    tmp_path, tokenizer_path, monkeypatch, inspect,
):
    root = tmp_path / "results"
    configs = tmp_path / "configs"
    downloads = tmp_path / "downloads"
    for directory in (root, configs, downloads):
        directory.mkdir()
    (configs / "input.jsonl").write_text(
        '{"id":"one","question":"hello","chatgpt_answers":["ok"],"human_answers":[]}\n'
    )
    calls = []
    judged = []

    async def completion(request):
        calls.append(request.headers.get("Authorization"))
        return web.json_response({"choices": [{"message": {"content": "secret-in-inspection"}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": 10, "completion_tokens": 1}})

    async def judge(request):
        judged.append(((await request.json())["messages"][1]["content"], request.headers.get("Authorization")))
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": '{"has_issue":false,"confidence":0.3}'}}]})

    model = web.Application()
    model.router.add_post("/judge", judge)
    model.router.add_post("/v1/chat/completions", completion)
    monkeypatch.delenv(KEY_ENV, raising=False)
    monkeypatch.setenv("PERF_TEST_UNRELATED_KEY", "unrelated-secret")
    async with TestServer(model) as server:
        base_url = str(server.make_url("")).rstrip("/")
        config = {"name": "Replay fixture", "seed": 77, "observation": {"enabled": False},
                  "response_quality": {"enabled": False, "judge": {"api_key_env": "PERF_TEST_UNRELATED_KEY"}},
                  "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "json", "data_files": "input.jsonl", "split": "train"}},
            "normalization": {"plugin": "openqa", "settings": {"tokenizer_path": str(tokenizer_path)}},
            "selector": {"plugin": "all", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": base_url, "model": "fixture", "stream": False, "max_tokens": 8,
                "api_key": "<| STR |>"}},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": 1, "stop": {"session_count": 1}, "on_exhausted": "error"}},
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": "unused.sqlite"}},
            "exporter": {},
        }}
        if inspect:
            monkeypatch.setenv("TEST_REPLAY_INSPECTOR", "judge-key")
            config["pipeline"]["saver"]["settings"]["body_store"] = {"enabled": True}
            config["pipeline"]["exporter"]["plugins"] = [{"plugin": "response-inspector", "settings": {
                "url": base_url + "/judge", "modelid": "judge", "apikey": "${TEST_REPLAY_INSPECTOR}",
            }}]
        (configs / "run.yaml").write_text(yaml.safe_dump(config))
        async with TestClient(TestServer(create_app(root, config_root=configs))) as client:
            started = await client.post("/api/control/start", json={
                "config": "run.yaml", "parameters": {API_KEY: "fake-replay-key"},
            })
            assert started.status == 200
            run_id = (await started.json())["id"]
            grant, = started.cookies.values()
            assert grant["httponly"] and grant["path"] == f"/api/runs/{run_id}"
            directory = root / "runs" / run_id
            async with asyncio.timeout(45):
                while (record := task_records.read_record(directory))["status"] not in {"succeeded", "failed"}:
                    await asyncio.sleep(.05)
            assert record["status"] == "succeeded", (directory / "task.log").read_text()
            assert calls == ["Bearer fake-replay-key"]
            task_url = f"/api/runs/{run_id}"
            assert (await (await client.get(task_url)).json())["items"][0]["launch_available"]
            if inspect:
                store = directory / "response-bodies"
                answer, = (store / "review").glob("*.txt")
                assert answer.read_text() == "secret-in-inspection"
                for path in (answer, store / "index.sqlite"):
                    assert (await client.get(f"{task_url}/{path.relative_to(directory)}")).status == 404
            url = task_url + "/launch.yaml"
            assert (await client.get(task_url + "/launch.yaml")).status == 404
            denied = await client.post(url, json={"preview": False}, headers={"Origin": "https://external.test"})
            assert denied.status == 403
            preview = await client.post(url, json={"preview": True})
            downloaded = await client.post(url, json={"preview": False})
            assert preview.status == downloaded.status == 200
            assert preview.headers["Cache-Control"] == downloaded.headers["Cache-Control"] == "no-store"
            contents = (await downloaded.json())["text"]
            assert contents == (await preview.json())["text"] == (directory / LAUNCH_FILE).read_text()
            if os.name == "posix":
                assert (directory / LAUNCH_FILE).stat().st_mode & 0o777 == 0o600
            document = yaml.safe_load(contents)
            assert document["pipeline"]["executor"]["settings"]["base_url"] == base_url
            assert document["workbench_replay"]["credentials"] == {KEY_ENV: "fake-replay-key"}
            assert "unrelated-secret" not in contents
            assert "secret-in-inspection" not in contents and "judge-key" not in contents
            assert b"fake-replay-key" not in (directory / "results.sqlite").read_bytes()
            assert b"fake-replay-key" not in (directory / "task.log").read_bytes()
            client.session.cookie_jar.clear()
            assert (await client.post(url, json={"preview": False})).status == 404
            assert not (await (await client.get(task_url)).json())["items"][0]["launch_available"]

        replay = downloads / "launch.yaml"
        replay.write_text(contents)
        assert await main.run_config(replay) == 0
        assert await main.run_config(replay) == 0
        assert KEY_ENV not in os.environ
        assert calls == ["Bearer fake-replay-key"] * 3
        assert judged == ([("secret-in-inspection", "Bearer judge-key")] * 3 if inspect else [])
        assert len(list(downloads.glob("perf-run-*/results.sqlite"))) == 2
        assert (directory / "results.sqlite").is_file()
        await asyncio.to_thread(task_retention._clean_task, root, run_id, datetime(2099, 1, 1, tzinfo=timezone.utc))
        assert not (directory / LAUNCH_FILE).exists()


async def test_first_parallel_starts_keep_both_launch_downloads_in_one_browser(tmp_path, monkeypatch):
    from aiohttp import DummyCookieJar
    from perf_benchmark.app.control import RunControl
    from perf_benchmark.app.launch_record import save_launch_record

    configs = tmp_path / "configs"
    configs.mkdir()

    async def start(self, name, *_args, replay_owner, **_kwargs):
        run_id = "run-" + name[0] * 32
        directory = self.result_root / "runs" / run_id
        directory.mkdir(parents=True)
        task_records.write_record(directory, {
            "id": run_id, "name": name, "status": "succeeded", "replay_owner": replay_owner,
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        })
        save_launch_record(directory, {"name": name}, configs)
        return run_id

    monkeypatch.setattr(RunControl, "start", start)
    async with TestClient(TestServer(create_app(tmp_path, config_root=configs)), cookie_jar=DummyCookieJar()) as client:
        responses = await asyncio.gather(
            client.post("/api/control/start", json={"config": "a"}),
            client.post("/api/control/start", json={"config": "b"}),
        )
        assert all(response.status == 200 for response in responses)
        cookies = {name: cookie.value for response in responses for name, cookie in response.cookies.items()}
        assert len(cookies) == 2
        for response in responses:
            run_id = (await response.json())["id"]
            downloaded = await client.post(f"/api/runs/{run_id}/launch.yaml",
                                           json={"preview": False}, cookies=cookies)
            assert downloaded.status == 200
        started = await client.post("/api/control/start", json={"config": "c"}, cookies=cookies)
        run_id = (await started.json())["id"]
        assert started.cookies.keys().isdisjoint(cookies)
        url = f"/api/runs/{run_id}/launch.yaml"
        assert (await client.post(url, json={"preview": False}, cookies=cookies)).status == 404
        new_cookie = {name: cookie.value for name, cookie in started.cookies.items()}
        assert (await client.post(url, json={"preview": False}, cookies=new_cookie)).status == 200


@pytest.mark.parametrize("factor,trigger,threshold", [(4, {"after_outputs": 2}, "500us"),
                                                       (8, {"after_first_output_ms": 7}, "1e3ns")])
async def test_launch_record_keeps_scheduler_forms(tmp_path, monkeypatch, factor, trigger, threshold):
    run_id = 'run-' + 'c' * 32
    directory = tmp_path / 'runs' / run_id
    directory.mkdir(parents=True)
    task_records.write_record(directory, {'id': run_id, 'name': 'Test', 'status': 'starting',
                                          'submitted_at': '2026-11-26T00:00:00+00:00'})
    scheduler = {
        'stop': {'session_count': {'per_concurrency': factor}},
        'cancel': {'model': 'constant', **trigger},
        'sweep': {'axis': 'max_concurrency', 'values': [2, 8], 'slo': {'rules': [
            {'metric': 'ttft', 'statistic': 'p90', 'op': 'le', 'value': threshold},
            {'metric': 'workload_rps', 'statistic': 'value', 'op': 'ge', 'value': '1e2req/s'},
        ]}},
        'on_exhausted': 'error',
    }
    assert validate_closed_loop(deepcopy(scheduler))['sweep']['session_counts'] == [2 * factor, 8 * factor]
    source = tmp_path / 'config.yaml'
    source.write_text(yaml.safe_dump({'pipeline': {
        'loader': {'plugin': 'hf-datasets', 'settings': {'dataset': 'public-org/corpus'}},
        'scheduler': {'plugin': 'turn-closed-loop', 'settings': scheduler},
    }}))

    async def execute(*_):
        return 0

    monkeypatch.setattr(main, '_run', execute)
    await main.run_config(source, directory / 'results.sqlite', task_id=run_id, task_name='Test')
    pipeline = yaml.safe_load((directory / LAUNCH_FILE).read_text())['pipeline']
    assert pipeline['scheduler']['settings'] == scheduler
    assert pipeline['loader']['settings']['dataset'] == 'public-org/corpus'


async def test_csv_download_exports_all_trial_statistics_from_sqlite_and_permanent_summary(store):
    root, database, sink, run, first = store
    finish = iso(BASE + 600_000)
    first.status, first.finished_at = "succeeded", finish
    second = Trial(
        id=f"{run.id}:trial-2", name="=C8, 第二轮", run_id=run.id, ordinal=1,
        status="succeeded", started_at=iso(BASE), finished_at=finish,
    )
    await sink.write_trial(first)
    await sink.write_trial(second)
    precise = .12212499992708331
    await sink.write_metric_points((
        MetricPoint("trial", first.id, "overall", "ttft", "am", precise, "s",
                    "fixture", "available", None, "transport"),
        MetricPoint("trial", first.id, "last30s", "ttft", "p90", .3, "s",
                    "fixture", "available", None, "transport"),
        MetricPoint("trial", second.id, "overall", "ttft", "p90", .4, "s",
                    "fixture", "available", None, "transport"),
        MetricPoint("trial", second.id, "steady_occupancy", "itl", "am", None, "ms",
                    "fixture", "unavailable", "insufficient_output_events", None),
        MetricPoint("trial", second.id, "overall", "failed", "value", 0, "requests",
                    "fixture", "available", None, "transport"),
        MetricPoint("trial", second.id, "overall", "tpot", "twm", 10, "ms",
                    "fixture", "available", None, "transport"),
        MetricPoint("trial", first.id, "timeline:0", "ttft", "p99", .9, "s",
                    "fixture", "available", None, "transport"),
        MetricPoint("run", run.id, "overall", "ttft", "p99", .8, "s",
                    "fixture", "available", None, "transport"),
    ))
    await sink.write_metric_points(tuple(
        MetricPoint("trial", second.id, "overall", f"extra_{index}", "value", index, "tokens",
                    "fixture", "available", None, "transport")
        for index in range(1201)
    ))
    run.status, run.finished_at = "succeeded", finish
    await sink.finalize(run)

    async def download():
        async with TestClient(TestServer(create_app(root))) as client:
            response = await client.get(f"/api/runs/{run.id}/trial-metrics.csv?trial={first.id}&window=overall")
            assert response.status == 200
            assert response.headers["Content-Disposition"] == 'attachment; filename="trial-metrics.csv"'
            return await response.read()

    exported = await download()
    document = csv.DictReader(io.StringIO(exported.decode("utf-8-sig")))
    assert document.fieldnames[:9] == [
        "轮次", "轮次名称", "统计时段", "指标", "统计项", "数值", "单位", "数据状态", "不可用原因",
    ]
    rows = list(document)
    by_key = {
        (row["轮次 ID"], row["时段代码"], row["指标代码"], row["统计项代码"]): row
        for row in rows
    }
    assert len(by_key) == len(rows) == 1209
    assert all(row["测试任务 ID"] == run.id for row in rows)
    assert {row["时段代码"] for row in rows} == {"overall", "last30s", "steady_occupancy"}
    assert {row["轮次"] for row in rows} == {"1", "2"}
    mean = by_key[first.id, "overall", "ttft", "am"]
    assert mean["指标"] == "首个输出耗时（TTFT）" and mean["统计项"] == "算术平均值"
    assert mean["数值"] == str(precise) and mean["单位"] == "秒（s）"
    assert by_key[first.id, "overall", "ttft", "n"]["单位"] == "样本（samples）"
    p90 = by_key[first.id, "last30s", "ttft", "p90"]
    assert p90["统计时段"] == "最后 30 秒"
    assert p90["统计项"] == "P90 分位值" and p90["数值"] == "0.3"
    assert by_key[second.id, "overall", "ttft", "p90"]["轮次名称"] == "'=C8, 第二轮"
    assert by_key[second.id, "overall", "tpot", "twm"]["统计项"] == "Token 加权平均值"
    custom = by_key[second.id, "overall", "extra_1200", "value"]
    assert custom["指标"] == "extra_1200" and custom["数值"] == "1200.0"
    zero = by_key[second.id, "overall", "failed", "value"]
    assert float(zero["数值"]) == 0 and zero["数据状态"] == "可用"
    unavailable = by_key[second.id, "steady_occupancy", "itl", "am"]
    assert unavailable["数值"] == "" and unavailable["数据状态"] == "不可用"
    assert unavailable["不可用原因"] == "输出事件不足，无法计算（insufficient_output_events）"

    await sink.close()
    result = await asyncio.to_thread(
        cleanup, archive_path(database), now=datetime(2020, 1, 10, tzinfo=timezone.utc),
    )
    assert result["state"] == "detail_expired"
    assert not database.exists()
    assert await download() == exported


async def test_derived_html_works_without_a_saved_report_and_requires_terminal_results(store):
    root, database, sink, run, _ = store
    private = database.parent / "response-bodies" / "review" / "answer"
    private.parent.mkdir(parents=True)
    private.write_text("secret-in-inspection")
    base = f"/api/runs/{run.id}"
    async with TestClient(TestServer(create_app(root))) as client:
        for filename in ("report.html", "trial-metrics.csv"):
            assert (await client.get(f"{base}/{filename}")).status == 409
        run.status, run.finished_at = "succeeded", iso(BASE + 600_000)
        await sink.finalize(run)
        report = await client.get(base + "/report.html")
        assert report.status == 200 and report.content_type == "text/html"
        body = await report.text()
        assert "initializeReport();" in body and run.id in body
        assert "secret-in-inspection" not in body
        metrics = await client.get(base + "/trial-metrics.csv")
        assert metrics.status == 200 and b"secret-in-inspection" not in await metrics.read()
        assert list(root.rglob("report.html")) == []
        assert (await client.get(base + "/launch.yaml")).status == 404
        assert (await client.get("/api/runs/unknown/trial-metrics.csv")).status == 404

async def test_managed_download_cannot_substitute_an_imported_result_with_the_same_id(tmp_path, stage_context):
    run_id = "run-" + "b" * 32
    run = Run(id=run_id, name="Imported", status="succeeded", created_at=iso(BASE), finished_at=iso(BASE))
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(tmp_path / "imported.db")}), run,
                                     stage_context("saver", run=run))
    await sink.close()
    directory = tmp_path / "runs" / run_id
    directory.mkdir(parents=True)
    task_records.write_record(directory, {"id": run_id, "name": "Managed", "status": "failed",
                                          "submitted_at": iso(BASE)})
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        for filename in ("report.html", "trial-metrics.csv"):
            assert (await client.get(f"/api/runs/{run_id}/{filename}")).status == 409
