import asyncio
from pathlib import Path
import sys

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app import workbench_presets as presets
from perf_benchmark.app.results import create_app

DIRECTORY = Path("examples/workbench")
TEMPLATES = sorted(DIRECTORY.glob("*.yaml"))
ANSWERS = dict(base_url="http://inference:8000", model="chat", api_key="", data_files="requests.jsonl",
               engines="https://inference:9443/prom/metrics", gpu=["http://gpu-a:9400/metrics", "http://[::1]:8082/metrics"],
               values=[1, 2, 4], min=2, max=4, max_concurrency=4, max_active_sessions=4,
               session_count=[100, 200, 400], duration_s=8.5, request_rate=3.5, session_rate=2.5, gpu_count=1,
               path=".", input=20, sessions=10, output_tokens=2, shared_prefix_ratio=0.5)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.delenv("PERF_WORKBENCH_PRESETS", raising=False)
    monkeypatch.setattr(presets, "WORK", tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/requests.jsonl").write_text("{}\n")
    (tmp_path / "tokenizer").mkdir()
    return tmp_path


def inputs(fields):
    return {key: ANSWERS[key.split("/")[-1]] for key in fields}


async def test_clean_workbench_serves_archived_templates_after_restart(workspace):
    configs = workspace / "user-configs"
    configs.mkdir()
    originals = {f"preset:{p.stem}": p for p in TEMPLATES}
    for startup in range(2):
        async with TestClient(TestServer(create_app(workspace, config_root=configs))) as client:
            listing = await (await client.get("/api/control/configs")).json()
            expected = list(originals) + (["mine.yaml"] if startup else [])
            assert listing["configs"] == expected
            for name, path in originals.items():
                response = await client.get("/api/control/template", params={"name": name})
                assert response.status == 200 and await response.read() == path.read_bytes()
                preview = await (await client.get("/api/control/config", params={"name": name})).json()
                assert preview["fields"] == presets.read_template(path).fields
            if not startup:
                assert not list(configs.iterdir())
                content = TEMPLATES[0].read_text().replace("并发扫描", "我的扫描")
                upload = await client.post("/api/control/upload", json={"name": "mine.yaml", "content": content})
                assert upload.status == 200
    assert (configs / "mine.yaml").read_text() == content


@pytest.mark.parametrize("path", [p for p in TEMPLATES if (Path("examples/scenarios") / p.name).is_file()], ids=lambda p: p.stem)
def test_typed_templates_bind_and_preserve_load_policy(path, workspace):
    template = presets.read_template(path)
    assert all(f["hint"] for f in template.fields.values())
    assert {key for key, field in template.fields.items() if not field["required"]} == {
        presets.API_KEY, "/observation/targets/engines", "/observation/targets/gpu"}
    assert template.fields["/observation/targets/gpu"]["kind"] == "STR[]"
    answers = inputs(template.fields)
    del answers[presets.API_KEY]
    text, env = presets.launch_yaml(template, answers)
    assert not env and "<|" not in text
    config = yaml.safe_load(text)
    assert config["observation"]["targets"] == {
        "engines": [{"address": "inference:9443", "scheme": "https", "metrics_path": "/prom/metrics", "service_name": "inference"}],
        "gpu": [{"address": address, "scheme": "http", "metrics_path": "/metrics", "service_name": "gpu-exporter"}
                for address in ("gpu-a:9400", "[::1]:8082")],
    }
    pipeline = config["pipeline"]
    original = yaml.safe_load((Path("examples/scenarios") / path.name).read_text())["pipeline"]
    assert pipeline["normalization"]["settings"]["tokenizer_path"] == str(workspace / "tokenizer")
    assert pipeline["loader"]["settings"]["data_files"] == str(workspace / "data/requests.jsonl")
    assert pipeline["executor"]["settings"]["connection_scope"] == original["executor"]["settings"]["connection_scope"]
    assert pipeline["exporter"]["plugins"] == [{"plugin": "html"}]
    scheduler = pipeline["scheduler"]["settings"]
    expected = original["scheduler"]["settings"]
    for key in answers:
        if key.startswith("/pipeline/scheduler/settings/"):
            parts = key.split("/")[4:]
            group = expected
            for part in parts[:-1]:
                group = group[part]
            group[parts[-1]] = answers[key]
    if "search" in expected.get("sweep", {}):
        expected["sweep"]["search"]["initial"] = 2
        assert scheduler["sweep"]["slo"]["min_samples"] == 100
        assert scheduler["stop"] == {"session_count": 128}
    assert scheduler == expected


async def test_download_upload_typed_preview_and_launch(workspace, monkeypatch):
    snapshots = []
    original_spawn = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        snapshot = Path(args[args.index("run") + 1])
        snapshots.append((snapshot.read_text(), kwargs["env"]))
        process = await original_spawn(sys.executable, "-S", "-c", "pass", stdout=kwargs["stdout"])
        await process.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        catalog = await (await client.get("/api/control/configs")).json()
        assert len(catalog["configs"]) == 13
        name = catalog["configs"][0]
        response = await client.get("/api/control/template", params={"name": name})
        assert await response.text() == TEMPLATES[0].read_text()
        source = (await response.text()).replace("stream: true", 'stream: "<| BOOL |>" # 是否流式输出')
        upload = await client.post("/api/control/upload", json={"name": "custom.yaml", "content": source})
        assert upload.status == 200, await upload.text()
        fields = (await (await client.get("/api/control/config", params={"name": "custom.yaml"})).json())["fields"]
        stream = presets.EXECUTOR + "stream"
        assert fields.pop(stream) == {"kind": "BOOL", "required": True, "hint": "是否流式输出"}
        params = {**inputs(fields), stream: False, presets.API_KEY: "example-credential"}
        values = "/pipeline/scheduler/settings/sweep/values"
        count = "/pipeline/scheduler/settings/stop/session_count"
        assert fields[count]["concurrency"] == values
        for invalid in ([100, 200], [100, 200, 300, 400], [100, False, 400], [100, 0, 400], 100, {"per_concurrency": 2}):
            rejected = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": params | {count: invalid}})
            assert rejected.status == 400
        for change in ({stream: "false"}, {values: [True]}, {values: [1.2]}, {presets.DATASET: "/etc/passwd"},
                       {"/observation/targets/engines": "ftp://bad:8000/metrics"},
                       {"/observation/targets/gpu": "http://valid:9400/metrics"},
                       {"/observation/targets/gpu": ["http://valid:9400/metrics", "http://user:pass@bad"]},
                       {"/observation/targets/gpu": ["http://valid/metrics,http://other/metrics"]},
                       {"/observation/targets/gpu": ["http://valid/<|STR[]?|>"]},
                       {"/observation/targets/gpu": [False]},
                       {"fixed-setting": 3}, {presets.EXECUTOR + "base_url": "https://name:password@host"}):
            bad = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": params | change})
            assert bad.status == 400
        for bad_params in (params | {presets.API_KEY: "<| PAD |>"}, params | {presets.EXECUTOR + "model": "x<| INT? |>"},
                           params | {stream: None}, params | {values: [0]}, params | {values: [1, 1]},
                           {k: v for k, v in params.items() if k != presets.DATASET}):
            rejected = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": bad_params})
            assert rejected.status == 400
        assert not snapshots
        assert not list(workspace.glob("runs/run-*"))
        good = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": params | {count: [100, 200, 400]}})
        assert good.status == 200, await good.text()
    [(text, env)] = snapshots
    assert "example-credential" not in text and env[presets.KEY_ENV] == "example-credential"
    settings = yaml.safe_load(text)["pipeline"]["executor"]["settings"]
    assert yaml.safe_load(text)["pipeline"]["scheduler"]["settings"]["stop"] == {"session_count": [100, 200, 400]}
    assert settings["stream"] is False and settings["api_keys"] == [{"env": presets.KEY_ENV}]
    assert (workspace / "custom.yaml").read_text() == source


@pytest.mark.parametrize("group,endpoint,expected", [
    ("gpu", [], {}), ("engines", "https://engine", {"engines": [
        {"address": "engine:443", "scheme": "https", "metrics_path": "/metrics", "service_name": "inference"}]}),
    ("gpu", ["http://gpu/custom"], {"gpu": [
        {"address": "gpu:80", "scheme": "http", "metrics_path": "/custom", "service_name": "gpu-exporter"}]}),
])
def test_optional_monitoring_groups(workspace, group, endpoint, expected):
    template = presets.read_template(TEMPLATES[0])
    params = inputs({k: v for k, v in template.fields.items() if v["required"]})
    rendered, _ = presets.launch_yaml(template, params | {f"/observation/targets/{group}": endpoint})
    assert yaml.safe_load(rendered)["observation"]["targets"] == expected


def test_session_counts_validate_against_fixed_template_points(workspace):
    path = workspace / "fixed-points.yaml"
    path.write_text(TEMPLATES[0].read_text().replace('values: "<| INT[] |>"', "values: [4, 2]"))
    template = presets.read_template(path)
    count = presets.SCHEDULER + "stop/session_count"
    assert template.fields[count]["concurrency"] == [4, 2]
    with pytest.raises(ValueError):
        presets.launch_yaml(template, inputs(template.fields) | {count: [100]})
    template = presets.read_template(path)
    text, _ = presets.launch_yaml(template, inputs(template.fields) | {count: [40, 20]})
    assert yaml.safe_load(text)["pipeline"]["scheduler"]["settings"]["stop"] == {"session_count": [40, 20]}


def test_reject_undersampled_search(workspace):
    path = next(DIRECTORY.glob("09-*"))
    template = presets.read_template(path)
    with pytest.raises(ValueError, match="至少需要 132 个会话"):
        presets.launch_yaml(template, inputs(template.fields) | {"/pipeline/scheduler/settings/sweep/search/max": 32})


def test_multi_turn_cap_rejected_before_launch(workspace):
    template = presets.read_template(TEMPLATES[2])
    cap = presets.SCHEDULER + "max_active_sessions"
    assert template.fields[cap]["minimumFrom"] == presets.SCHEDULER + "sweep/values"
    with pytest.raises(ValueError, match="至少应为 4"):
        presets.launch_yaml(template, inputs(template.fields) | {cap: 2})


@pytest.mark.parametrize("field,marker,value", [
    ("shared_prefix_ratio", "FLOAT", 0.5),
    ("shared_prefix_tokens", "INT", 10),
    ("target_prefix_hit_rate", "FLOAT", 0.45),
])
def test_prefix_task_generates_exact_ids(workspace, field, marker, value):
    import pyarrow.parquet as pq
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from transformers import PreTrainedTokenizerFast
    from perf_benchmark.app.workbench_prefix import prepare

    root = workspace / "tokenizer"
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "one": 1, "two": 2}, unk_token="[UNK]"))
    PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="[UNK]").save_pretrained(root)
    path = workspace / "prefix.yaml"
    path.write_text(TEMPLATES[-1].read_text().replace(
        'shared_prefix_ratio: "<| FLOAT |>"', f'{field}: "<| {marker} |>"'))
    template = presets.read_template(path)
    key = "/generate_dataset/" + field
    assert template.fields[key]["kind"] == marker
    params = inputs({k: v for k, v in template.fields.items() if k != key}) | {key: value}
    text, _ = presets.launch_yaml(template, params)
    config = yaml.safe_load(text)
    fixed = workspace / "fixed-prefix.yaml"
    fixed.write_text(text)
    fixed_template = presets.read_template(fixed)
    assert fixed_template.fields == {}
    assert yaml.safe_load(presets.launch_yaml(fixed_template, {})[0]) == config
    prepare(config, workspace, root)
    result = Path(config["pipeline"]["loader"]["settings"]["data_files"])
    rows = pq.read_table(result).to_pylist()
    assert len(rows) == 10 and all(len(row["prompt"]) == 20 for row in rows)
    assert all(row["prompt"][:10] == rows[0]["prompt"][:10] for row in rows)
    assert yaml.safe_load(result.with_name("manifest.yaml").read_text())["shared_prefix_tokens"] == 10
    assert "generate_dataset" not in config


@pytest.mark.parametrize("ratio", [-0.5, 1.1, "50%", {"shared_prefix_tokens": 10}])
def test_invalid_prefix_ratio_rejected_before_registration(workspace, ratio):
    template = presets.read_template(TEMPLATES[-1])
    with pytest.raises(ValueError):
        presets.launch_yaml(template, inputs(template.fields) | {"/generate_dataset/shared_prefix_ratio": ratio})
    assert not (workspace / "runs").exists()


def test_aliases_lists_and_comments_bind_by_location(workspace):
    source = TEMPLATES[0].read_text() + '''
metadata:
  groups:
  - factor: &factor "<| FLOAT |>"  # 系数 # 可以为零
    enabled: "<| BOOL |>"  # 是否启用
  - factor: *factor
    enabled: false
  label: 'literal <|im_end|> suffix'
'''
    path = workspace / "nested.yaml"
    path.write_text(source)
    template = presets.read_template(path)
    assert template.fields["/metadata/groups/0/factor"] == {"kind": "FLOAT", "required": True, "hint": "系数 # 可以为零"}
    assert "/metadata/groups/1/factor" not in template.fields
    answers = inputs({k: v for k, v in template.fields.items() if not k.startswith("/metadata/")})
    text, _ = presets.launch_yaml(template, answers | {"/metadata/groups/0/factor": 0, "/metadata/groups/0/enabled": False})
    meta = yaml.safe_load(text)["metadata"]
    assert meta["groups"] == [{"factor": 0.0, "enabled": False}] * 2
    assert type(meta["groups"][1]["factor"]) is float
    assert meta["label"] == "literal <|im_end|> suffix"


@pytest.mark.parametrize("change", [
    ('"<| INT[] |>"', '"<| PAD |>"'),
    ('timeout_seconds: 120', 'timeout_seconds: &shared "<| STR |>"'),
])
def test_unknown_marker_and_aliased_secret_rejected(workspace, change):
    source = TEMPLATES[0].read_text().replace(*change)
    if "&shared" in source:
        source = source.replace('api_key: "<| STR? |>"', 'api_key: *shared')
    path = workspace / "invalid.yaml"
    path.write_text(source)
    with pytest.raises(ValueError, match="占位符"):
        presets.read_template(path)


def test_optional_omissions_preserve_false_zero_and_list_positions(workspace):
    source = TEMPLATES[0].read_text() + """
metadata:
  flags: ["<| STR? |>", keep, "<| INT? |>", "<| BOOL? |>"]
  factor: &factor "<| FLOAT? |>"
  copy: *factor
  numbers: "<| INT[]? |>"
  names: "<| STR[] |>"
  extra: "<| STR[]? |>"
"""
    path = workspace / "optional.yaml"
    path.write_text(source)
    template = presets.read_template(path)
    values = inputs({k: v for k, v in template.fields.items() if v["required"] and k != "/metadata/names"})
    with pytest.raises(ValueError, match="必填"):
        presets.launch_yaml(template, values | {"/metadata/names": []})
    template = presets.read_template(path)
    values["/metadata/names"] = ["worker A", "worker B"]
    text, environment = presets.launch_yaml(template, values | {
        "/metadata/flags/2": 0, "/metadata/flags/3": False, "/metadata/numbers": None})
    assert not environment and "<|" not in text
    config = yaml.safe_load(text)
    assert config["metadata"] == {"flags": ["keep", 0, False], "names": ["worker A", "worker B"]}
    assert [type(x) for x in config["metadata"]["flags"]] == [str, int, bool]
    assert "api_key" not in config["pipeline"]["executor"]["settings"]


@pytest.mark.parametrize("line", [
    'label: "model-<| PAD |>"', 'label: "model-<| STR? |>"', '"key<| INT |>": true',
    r'label: "prefix\x3c| PAD |>"',
])
def test_embedded_marker_in_fixed_config_cannot_launch(workspace, line):
    path = workspace / "fixed.yaml"
    path.write_text(line)
    with pytest.raises(ValueError, match="占位符|字段名"):
        presets.read_template(path)

def test_plain_yaml_with_comment_or_escape_keeps_normal_alias_handling(workspace):
    path = workspace / "ordinary.yaml"
    path.write_text(r'''# documentation example: <| PAD |>
notes: &shared ["quoted\ntext"]
copy: *shared
''')
    assert presets.read_template(path) is None


@pytest.mark.parametrize("name", ["empty.jsonl", "wrong.mp3"])
def test_unusable_local_dataset_is_rejected_before_launch(workspace, name):
    (workspace / "data" / name).write_text("" if name == "empty.jsonl" else "data")
    template = presets.read_template(TEMPLATES[0])
    with pytest.raises(ValueError, match="数据集路径、文件格式"):
        presets.launch_yaml(template, inputs(template.fields) | {presets.DATASET: name})
