"""Method templates resolve the same native configuration for preview and launch."""

import json

from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app import workbench_presets as presets
from perf_benchmark.app.results import create_app


FORM = """\
name: 选择运行方式
pipeline:
  loader: {plugin: hf-datasets}
  normalization: {settings: {}}
  executor: {plugin: openai-chat, settings: {}}
  scheduler:
    plugin: turn-closed-loop
    settings: {max_concurrency: &concurrency "<| INT?=8 |>"}
workbench:
  group: dataset
  dataset: {accepts: [openqa, sharegpt]}
  controls:
    replay:
      label: 回放方式
      options:
        sessions:
          label: 多轮会话
          adapters: [sharegpt]
          apply:
            pipeline:
              scheduler: {plugin: session-closed-loop, settings: {max_active_sessions: *concurrency}}
        turns: {label: 独立请求}
    warmup:
      label: 首轮预热
      when: {replay: sessions}
      advanced: true
      options:
        none: {label: 关闭}
        first:
          label: 预热首轮
          apply:
            application:
              preparation: {cache_warmup: {source: first_turns, sessions: "<| INT?=2 |>"}}
    stop:
      label: 结束条件
      options:
        once: {label: 一遍}
        timed:
          label: 时长
          apply:
            pipeline:
              scheduler:
                settings:
                  stop: {duration_s: {$field: "<| DURATION?=20m |>", label: 运行时长}}
                  on_exhausted: cycle
"""


def test_controls_resolve_only_active_fields_and_keep_shared_anchors(tmp_path):
    path = tmp_path / "method.yaml"
    path.write_text(FORM)
    template = presets.read_template(path, adapter="sharegpt", options={"warmup": "first", "stop": "timed"})
    assert template.group == "dataset"
    assert template.controls["replay"]["value"] == "sessions"
    assert template.controls["warmup"]["advanced"]
    cap = presets.SCHEDULER + "max_concurrency"
    duration = presets.SCHEDULER + "stop/duration_s"
    assert len(template.bindings[cap]) == 2
    assert presets.preview_fields(template)[duration]["default"] == "20m"
    presets._bind_parameters(template, {cap: 4, duration: "7d"})
    scheduler = template.config["pipeline"]["scheduler"]
    assert scheduler == {"plugin": "session-closed-loop", "settings": {
        "max_concurrency": 4, "max_active_sessions": 4, "stop": {"duration_s": 604800}, "on_exhausted": "cycle"}}
    assert template.config["application"]["preparation"]["cache_warmup"]["sessions"] == 2
    assert "workbench" not in template.config

    single = presets.read_template(path, adapter="openqa")
    assert single.controls["replay"]["value"] == "turns" and "warmup" not in single.controls
    assert duration not in single.fields
    assert "application" not in single.config
    with pytest.raises(ValueError):
        presets.read_template(path, adapter="openqa", options={"warmup": "first"})
    with pytest.raises(ValueError):
        presets._bind_parameters(single, {duration: "3s"})


def test_method_download_checks_inactive_inspector_option(tmp_path):
    path = tmp_path / "method.yaml"
    path.write_text(FORM + '''
    inspect:
      label: 回答检查
      options:
        none: {label: 关闭}
        judge:
          label: 检查
          apply:
            pipeline:
              exporter:
                plugins: [{plugin: response-inspector, settings: {apikey: literal-test-value}}]
''')
    for read in (presets.shareable_template, presets.read_template):
        with pytest.raises(ValueError) as error:
            read(path)
        assert "literal-test-value" not in str(error.value)


def test_unselected_method_option_cannot_publish_a_literal_service_key(tmp_path):
    path = tmp_path / "method.yaml"
    path.write_text(FORM + '''
    endpoint:
      label: 服务
      options:
        default: {label: 普通服务}
        alternate:
          label: 其他服务
          apply: {pipeline: {executor: {settings: {api_key: private-value}}}}
''')
    with pytest.raises(ValueError) as error:
        presets.shareable_template(path)
    assert "private-value" not in str(error.value)


async def test_http_method_selection_rechecks_adapter_revision_and_active_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(presets, "WORK", tmp_path)
    monkeypatch.delenv("PERF_WORKBENCH_PRESETS", raising=False)
    for name in ("configs", "datasets", "results"):
        (tmp_path / name).mkdir()
    app = create_app(tmp_path / "results", config_root=tmp_path / "configs")
    async with TestClient(TestServer(app)) as client:
        saved = {}
        for adapter in ("sharegpt", "openqa", "embedding"):
            asset = adapter + ".jsonl"
            (tmp_path / "datasets" / asset).write_text("{}\n")
            body = {"asset": asset, "display_name": adapter, "normalization": {"plugin": adapter},
                    "sources": {"main": {"dataset": "json", "data_files": ".", "split": "train"}}, "default_source": "main"}
            response = await client.post("/api/control/datasets/save", json=body)
            assert response.status == 200, await response.text()
            record = await response.json()
            saved[adapter] = {k: record[k] for k in ("id", "revision")}

        method = "preset:01-fixed-concurrency"
        url = "/api/control/config"
        query = {"name": method}
        initial = await (await client.get(url, params=query)).json()
        assert initial["controls"] == initial["fields"] == {}
        assert {x["normalization"] for x in initial["dataset"]["items"]} == {"openqa", "sharegpt"}
        for adapter, record in saved.items():
            params = {**query, "dataset": record["id"], "revision": record["revision"]}
            response = await client.get(url, params=params)
            if adapter == "embedding":
                assert response.status == 400
                continue
            preview = await response.json()
            assert ("warmup" in preview["controls"]) == (adapter == "sharegpt")
            stale = await client.get(url, params={**params, "revision": "old"})
            assert stale.status == 409

        data = saved["openqa"]
        params = {**query, "dataset": data["id"], "revision": data["revision"]}
        choices = {"stop": "duration", "output": "uniform"}
        preview = await (await client.get(url, params={**params, "options": json.dumps(choices)})).json()
        duration = presets.SCHEDULER + "stop/duration_s"
        assert preview["fields"][duration]["default"] == "20m"
        start = {"config": method, "dataset": data}
        for override in ({"options": {"warmup": "first_turns"}}, {"parameters": {duration: "7d"}}):
            response = await client.post("/api/control/start", json={**start, **override})
            assert response.status == 400
        assert not (tmp_path / "results" / "runs").exists()
