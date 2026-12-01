import asyncio
from copy import deepcopy
import csv
from datetime import datetime, timezone
import io

from aiohttp.test_utils import TestClient, TestServer
import pytest
import yaml

from perf_benchmark.app import main, task_records, task_retention
from perf_benchmark.app.launch_record import PUBLIC_LAUNCH_FILE
from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.contracts.results import MetricPoint
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.scheduler.turn_closed_loop import validate as validate_closed_loop
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path, cleanup
from tests.observation.test_results_service import BASE, iso, store as store


async def test_managed_launch_download_uses_effective_config_without_credentials(tmp_path, monkeypatch):
    run_id = 'run-' + 'a' * 32
    directory = tmp_path / 'runs' / run_id
    directory.mkdir(parents=True)
    task_records.write_record(directory, {
        'id': run_id, 'name': 'Effective run', 'status': 'starting',
        'dataset': {'id': 'multi-turn', 'revision': 'a' * 64, 'source': 'train',
                    'normalization': {'settings': {'other': 'secret-in-dataset'}}},
        'scenario_name': 'Saved scenario', 'submitted_at': '2026-11-26T00:00:00+00:00',
    })
    # Unmarked files created by an older local tool are never offered for download.
    historical = directory / "launch.yaml"
    historical.write_text("prompt: secret-in-historical-yaml")
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        api = f"/api/runs/{run_id}"
        assert (await client.get(api + "/launch.yaml")).status == 404
        assert not (await (await client.get(api)).json())["items"][0]["launch_available"]
        public = directory / PUBLIC_LAUNCH_FILE
        public.symlink_to(historical)
        assert (await client.get(api + "/launch.yaml?preview=1")).status == 404
        public.unlink()
        previous = "seed: 17\npipeline: {loader: {plugin: hf-datasets, settings: {dataset: old-team/private, split: train}}}"
        public.write_text(previous)
        preview = await (await client.get(api + "/launch.yaml?preview=1")).json()
        downloaded = await (await client.get(api + "/launch.yaml")).text()
        assert downloaded == preview['text'] and 'old-team/private' not in downloaded
        assert yaml.safe_load(downloaded) == {
            'seed': 17, 'pipeline': {'loader': {'plugin': 'hf-datasets', 'settings': {'split': 'train'}}},
        }
        assert public.read_text() == previous
    temporary = directory / '.launch.yaml'
    templates = tmp_path / 'templates'
    (templates / 'private-team' / 'corpus').mkdir(parents=True)
    monkeypatch.setenv('PERF_WORKBENCH_TEMPLATE_DIR', str(templates))
    temporary.write_text('''name: template title
seed: 77
metadata: {description: secret-in-metadata}
custom: {endpoint: secret-in-extension}
hooks:
  events:
    trial.before_start:
      - hook: request-parameters
        settings: {parameters: {temperature: 0, extra_body: {note: secret-in-body}}}
      - hook: custom
        settings: {parameters: {temperature: 9}}
pipeline:
  loader:
    plugin: hf-datasets
    settings: {dataset: private-team/corpus, split: train, data_files: /private/path/corpus.jsonl}
  scheduler:
    plugin: turn-open-loop
    settings:
      max_pending_sessions: 128
      retry: {model: constant, on_status: [failed], probability: 0.5, max_attempts: 3, delay_s: 1}
      cancel: {model: constant, probability: 0.1, after_outputs: {min: 3, max: 8}}
      sweep: {axis: request_rate, values: [0.5, 2], nextn: 1, acceptance_rate: 1}
      stop: {session_count: [10, 40]}
  executor:
    plugin: openai-chat
    settings:
      model: actual-model
      prompt: secret-in-prompt
      messages: [{role: user, content: secret-in-message}]
      api_keys: [{env: PERF_WORKBENCH_RUN_API_KEY}]
      extra_headers: {X-Custom-Key: private-value}
      base_url: https://example.test/v1?auth=private-query
  saver: {plugin: template-only, settings: {path: ignored.sqlite}}
''')

    async def execute(config, *_):
        assert config['pipeline']['executor']['settings']['extra_headers']['X-Custom-Key'] == 'private-value'
        assert config['pipeline']['executor']['settings']['base_url'].endswith('auth=private-query')
        return 0

    monkeypatch.setattr(main, '_run', execute)
    database = directory / 'results.sqlite'
    assert await main.run_config(temporary, database, task_id=run_id, task_name='Effective run') == 0
    assert not temporary.exists()
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        task = f'/api/runs/{run_id}'
        record = (await (await client.get(task)).json())['items'][0]
        assert record['launch_available']
        url = task + '/launch.yaml'
        preview = await client.get(url + '?preview=1')
        assert preview.status == 200
        source = (await preview.json())['text']
        download = await client.get(url)
        assert download.headers['Content-Disposition'] == 'attachment; filename="launch.yaml"'
        assert await download.text() == source
    assert 'private-value' not in source and 'private-query' not in source
    config = yaml.safe_load(source)
    for omitted in ('secret-in-', '/private/path', 'PERF_WORKBENCH_RUN_API_KEY', 'example.test', 'extra_headers'):
        assert omitted not in source
    assert config['pipeline']['scheduler']['settings'] == {
        'max_pending_sessions': 128,
        'retry': {'model': 'constant', 'on_status': ['failed'], 'probability': 0.5, 'max_attempts': 3, 'delay_s': 1},
        'cancel': {'model': 'constant', 'probability': 0.1, 'after_outputs': {'min': 3, 'max': 8}},
        'sweep': {'axis': 'request_rate', 'values': [0.5, 2], 'nextn': 1, 'acceptance_rate': 1},
        'stop': {'session_count': [10, 40]},
    }
    assert config['name'] == 'Effective run' and config['seed'] == 77
    assert config['hooks']['events']['trial.before_start'] == [
        {'hook': 'request-parameters', 'settings': {'parameters': {'temperature': 0}}},
    ]
    assert config['dataset_binding'] == {'id': 'multi-turn', 'revision': 'a' * 64, 'source': 'train'}
    assert config['pipeline']['saver'] == {'plugin': 'sqlite'}
    assert config['pipeline']['loader']['settings'] == {'split': 'train'}
    settings = config['pipeline']['executor']['settings']
    assert settings['model'] == 'actual-model'
    assert settings == {'model': 'actual-model'}

    record = task_records.read_record(directory)
    record.update(status="failed", finished_at="2026-11-26T00:00:00+00:00")
    task_records.write_record(directory, record)
    await asyncio.to_thread(task_retention._clean_task, tmp_path, run_id, datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert (directory / PUBLIC_LAUNCH_FILE).is_file()
    await asyncio.to_thread(task_retention.delete_task, tmp_path, run_id)
    assert not directory.exists()


@pytest.mark.parametrize("factor,trigger,threshold", [(4, {"after_outputs": 2}, "500us"),
                                                       (8, {"after_first_output_ms": 7}, "1e3ns")])
async def test_launch_record_keeps_public_scheduler_forms(tmp_path, monkeypatch, factor, trigger, threshold):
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
    pipeline = yaml.safe_load((directory / PUBLIC_LAUNCH_FILE).read_text())['pipeline']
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
    root, _, sink, run, _ = store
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
