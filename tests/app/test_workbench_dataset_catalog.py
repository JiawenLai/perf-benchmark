import asyncio
import json
from pathlib import Path
import re
import shutil
import sys

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest
import yaml

from perf_benchmark.app import task_records, workbench_presets as presets
from perf_benchmark.app.control import CONTROL
from perf_benchmark.app.results import create_app
from perf_benchmark.plugins import create_registry


SCENE = Path("examples/workbench/02-concurrency-sweep.yaml")
SWEEP_OUTPUT = {"stop": "per_tier", "output": "uniform"}
CATALOG = "/api/control/datasets"
PREVIEW = "/api/control/config"
START = "/api/control/start"


@pytest.fixture
async def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(presets, "WORK", tmp_path)
    monkeypatch.delenv("PERF_WORKBENCH_PRESETS", raising=False)
    configs = tmp_path / "configs"
    configs.mkdir()
    root = tmp_path / "results"
    root.mkdir()
    for asset in ("qa", "other"):
        for split in ("train", "test"):
            directory = tmp_path / "datasets" / asset / split
            directory.mkdir(parents=True)
            (directory / "rows.jsonl").write_text('{"question":"q","chatgpt_answers":["a"]}\n')
    async with TestClient(TestServer(create_app(root, config_root=configs))) as client:
        yield client, configs, root


def registration(asset="qa", plugin="openqa"):
    return {
        "asset": asset,
        "display_name": "我的数据 " + asset,
        "normalization": {"plugin": plugin, "settings": {}},
        "default_source": "train",
        "sources": {
            "train": {"dataset": "json", "data_files": "train/rows.jsonl", "split": "train"},
            "test": {"dataset": "json", "data_files": ["test/rows.jsonl"], "split": "train"},
        },
    }


def scenario(configs, name, policy):
    config = presets.read_template(SCENE, adapter="openqa", options={"stop": "per_tier"}).config
    config["workbench"] = {"dataset": policy}
    config["pipeline"]["loader"]["settings"] = {"batch_rows": 16}
    (configs / name).write_text(yaml.safe_dump(config))


async def save(client, binding):
    response = await client.post(CATALOG + "/save", json=binding)
    assert response.status == 200, await response.text()
    return await response.json()


async def test_register_list_edit_and_validate_bounds(workspace):
    client, configs, _ = workspace
    saved = await save(client, registration())
    listing = await (await client.get(CATALOG)).json()
    assert "openqa" in listing["normalizations"]
    assert listing["items"] == [saved]
    assert (configs / ".dataset-bindings" / (saved["id"] + ".json")).is_file()

    duplicate = await client.post(CATALOG + "/save", json=registration())
    assert duplicate.status == 409
    update = registration() | {"id": saved["id"], "revision": saved["revision"], "display_name": "QA"}
    changed = await save(client, update)
    assert changed["id"] == saved["id"] and changed["revision"] != saved["revision"]
    stale = await client.post(CATALOG + "/save", json=update)
    assert stale.status == 409

    for outside in ("../qa/train/rows.jsonl", "/private/file.jsonl"):
        bad = registration("other")
        bad["sources"]["train"]["data_files"] = outside
        response = await client.post(CATALOG + "/save", json=bad)
        assert response.status == 400
    (configs.parent / "datasets/other/train/link.jsonl").symlink_to(
        configs.parent / "datasets/qa/train/rows.jsonl"
    )
    bad = registration("other")
    bad["sources"]["train"]["data_files"] = "train"
    response = await client.post(CATALOG + "/save", json=bad)
    assert response.status == 400
    invalid = await client.post(CATALOG + "/save", json=registration("other", "missing-plugin"))
    assert invalid.status == 400
    secret = registration("other")
    secret["sources"]["train"]["load_kwargs"] = {"token": "fixture-secret"}
    rejected = await client.post(CATALOG + "/save", json=secret)
    assert rejected.status == 400 and "fixture-secret" not in await rejected.text()

    response = await client.post(CATALOG + "/delete", json={"id": changed["id"], "revision": changed["revision"]})
    assert response.status == 200
    assert (configs.parent / "datasets/qa/train/rows.jsonl").is_file()


async def test_registration_forms_cover_documented_settings_and_installed_plugin_choices(workspace):
    from perf_benchmark.app.workbench_dataset_catalog import NORMALIZATION_OPTIONS

    client, _, _ = workspace
    catalog = await (await client.get(CATALOG)).json()
    forms = catalog["normalization_fields"]
    reference = Path("examples/config-reference.yaml").read_text().split("# 7.1 Normalization：")[1].split("# 7.2 ")[0]
    samples = yaml.safe_load("\n".join(
        line.removeprefix("#   ") for line in reference.splitlines() if re.match(r"^#   [\w-]+: \{", line)
    ))
    registry = create_registry()
    assert set(forms) == set(catalog["normalizations"]) == set(samples) == set(registry.names("normalization"))
    for name, fields in forms.items():
        sample = {key: value for key, value in samples[name].items() if key not in NORMALIZATION_OPTIONS}
        assert fields.keys() == sample.keys(), name
        parser = registry.resolve("normalization", name).settings_parser
        parser(sample)
        for key, field in fields.items():
            assert field["help"] and field["label"], (name, key)
            if "default" in field:
                assert parser({k: v for k, v in sample.items() if k != key})[key] == field["default"], (name, key)
            for choice in field.get("choices", []) if field["kind"] == "choice" else ():
                values = {**sample, key: choice}
                if name == "opencodereasoning" and key in {"config", "split"}:
                    values.update(config=choice, split=choice)
                parser(values)


async def test_dataset_adapter_save_validates_explicit_fields_and_leaves_room_for_scene_values(workspace):
    client, configs, _ = workspace
    for plugin, settings in [
        ("openqa", {"output_tokens": 64}), ("codeforces", {"include_io": "false"}),
        ("longbench_v1", {"output_tokens": False}), ("livecodebench", {"limit": 201}),
        ("global_mmlu", {"language": "invalid"}), ("longbench_v2", {"max_context_chars": 10, "truncate_chars": 11}),
        ("opencodereasoning", {"config": "split_0", "split": "split_1"}),
        ("mooncake_hf", {"field_mapping": {"bad": "messages"}}), ("mooncake_hf", {"filters": {"task": True}}),
    ]:
        body = registration(plugin=plugin)
        body["normalization"]["settings"] = settings
        response = await client.post(CATALOG + "/save", json=body)
        assert response.status == 400, (plugin, settings, await response.text())
    partial = registration(plugin="longbench_v2")
    partial["normalization"]["settings"] = {"truncate_chars": 10}
    saved = await save(client, partial)
    scenario(configs, "partial.yaml", {"accepts": ["longbench_v2"]})
    template = presets.read_template(configs / "partial.yaml")
    template.config["pipeline"]["normalization"]["settings"]["max_context_chars"] = 20
    client.server.app[CONTROL].datasets.bind(template, {"id": saved["id"], "revision": saved["revision"]})
    parsed = create_registry().resolve("normalization", "longbench_v2").settings_parser(
        template.config["pipeline"]["normalization"]["settings"]
    )
    assert (parsed["max_context_chars"], parsed["truncate_chars"]) == (20, 10)


@pytest.mark.parametrize("plugin,data_settings,length,fixed", [
    ("openqa", {}, None, None),
    ("gsm8k", {}, "1k", True),
    ("longbench_v1", {}, "2K", False),
    ("longbench_v1", {"output_tokens": 64}, 512, True),
])
async def test_launch_form_sets_each_request_budget_and_keeps_registered_questions(workspace, plugin, data_settings, length, fixed):
    client, configs, _ = workspace
    body = registration(plugin=plugin)
    body["normalization"]["settings"] = data_settings
    item = await save(client, body)
    query = {"name": "preset:02-concurrency-sweep", "dataset": item["id"], "revision": item["revision"],
             "options": json.dumps(SWEEP_OUTPUT)}
    fields = (await (await client.get(PREVIEW, params=query)).json())["fields"]
    prefix = "/hooks/events/trial.before_start/0/settings/parameters/"
    assert fields[prefix + "max_tokens"]["default"] == "1K"
    assert fields[prefix + "ignore_eos"]["options"] == [
        {"value": False, "label": "最多输出"}, {"value": True, "label": "固定输出"},
    ]
    params = {presets.BASE_URL: "http://localhost:8000", presets.MODEL: "chat",
              presets.SCHEDULER + "sweep/values": [1], presets.SCHEDULER + "stop/session_count": [1]}
    if length is not None:
        params.update({prefix + "max_tokens": length, prefix + "ignore_eos": fixed})
    selection = {"id": item["id"], "revision": item["revision"]}
    template = presets.read_template(SCENE, adapter=plugin, options=SWEEP_OUTPUT)
    text, _ = await presets.launch_yaml(template, params, catalog=client.server.app[CONTROL].datasets, selection=selection)
    config = yaml.safe_load(text)
    effective = {"2K": 2048, "1k": 1024, None: 1024, 512: 512}[length]
    assert config["hooks"]["events"]["trial.before_start"][0]["settings"]["parameters"] == {
        "max_tokens": effective, "ignore_eos": bool(fixed),
    }
    normalization = config["pipeline"]["normalization"]
    assert normalization["settings"] == ({"output_tokens": data_settings.get("output_tokens", effective)}
                                         if plugin == "longbench_v1" else {})
    assert normalization["plugin"] == plugin
    assert (configs.parent / "datasets/qa/train/rows.jsonl").read_text() == '{"question":"q","chatgpt_answers":["a"]}\n'
    assert (await (await client.get(CATALOG)).json())["items"][0] == item
    assert "$field" not in text and "<|" not in text and "generate_dataset" not in config


async def test_catalog_supports_saved_splits_and_removes_registration_with_files(workspace):
    from datasets import Dataset, DatasetDict, load_from_disk

    client, configs, _ = workspace
    DatasetDict({name: Dataset.from_dict({"question": [name]}) for name in ("train", "test")}).save_to_disk(
        configs.parent / "datasets/saved"
    )
    registration_body = registration("saved") | {
        "sources": {name: {"dataset": ".", "split": name} for name in ("train", "test")},
    }
    saved = await save(client, registration_body)
    directory = configs.parent / "datasets/saved"
    shutil.rmtree(directory / "train")
    scenario(configs, "saved.yaml", {"fixed": saved["id"], "source": "test"})
    selection = (await (await client.get(PREVIEW, params={"name": "saved.yaml"})).json())["dataset"]
    assert selection["items"][0]["sources"] == [{"id": "test", "split": "test", "recursive": False,
                                                  "paths": [str(directory / "test")]}]
    scenario(configs, "available.yaml", {"accepts": ["openqa"]})
    available = (await (await client.get(PREVIEW, params={"name": "available.yaml"})).json())["dataset"]
    assert available["items"][0]["sources"] == selection["items"][0]["sources"]
    assert available["items"][0]["default_source"] == "test"
    template = presets.read_template(configs / "saved.yaml")
    client.server.app[CONTROL].datasets.bind(template, {"revision": saved["revision"]})
    bound = template.config["pipeline"]["loader"]["settings"]["dataset"]
    dataset = load_from_disk(bound)
    assert isinstance(dataset, Dataset) and list(dataset["question"]) == ["test"]
    invalid = registration_body | {"id": saved["id"], "revision": saved["revision"],
                                   "sources": {"train": {"dataset": ".", "split": "unknown"}}}
    response = await client.post(CATALOG + "/save", json=invalid)
    assert response.status == 400 and "split" in await response.text()
    deleted = await client.post("/api/control/assets/datasets/delete", json={"name": "saved"})
    assert deleted.status == 200
    assert (await (await client.get(CATALOG)).json())["items"] == []
    assert not (configs.parent / "datasets/saved").exists()


async def test_failed_registration_removal_restores_asset(workspace, monkeypatch):
    client, configs, _ = workspace
    registered = await save(client, registration())
    directory = configs.parent / "datasets/qa"

    def fail_remove(_name):
        raise PermissionError("registration directory is read-only")

    monkeypatch.setattr(client.server.app[CONTROL].datasets, "remove_asset", fail_remove)
    response = await client.post("/api/control/assets/datasets/delete", json={"name": "qa"})
    assert response.status == 400
    assert (directory / "train/rows.jsonl").is_file()
    assert not list(directory.parent.glob(".removed-*"))
    assert (await (await client.get(CATALOG)).json())["items"] == [registered]


async def test_registration_requires_a_local_resource(workspace):
    client, _, _ = workspace
    body = registration() | {"sources": {"train": {"dataset": "org/fixture", "split": "test"}}}
    rejected = await client.post(CATALOG + "/save", json=body)
    assert rejected.status == 400
    del body["asset"]
    for request in (body, body | {"asset": None}):
        rejected = await client.post(CATALOG + "/save", json=request)
        assert rejected.status == 400
        assert "本地" in await rejected.text()
    assert (await (await client.get(CATALOG)).json())["items"] == []


async def test_remote_registration_on_disk_is_not_listed_or_bound(workspace):
    client, configs, _ = workspace
    local = await save(client, registration())
    remote = local | {"id": "f" * 32, "asset": None,
                      "sources": {"train": {"dataset": "org/fixture", "split": "test"}}}
    path = configs / ".dataset-bindings" / (remote["id"] + ".json")
    content = json.dumps(remote)
    path.write_text(content)
    assert (await (await client.get(CATALOG)).json())["items"] == [local]
    scenario(configs, "select.yaml", {"accepts": ["openqa"]})
    choices = await (await client.get(PREVIEW, params={"name": "select.yaml"})).json()
    assert [item["id"] for item in choices["dataset"]["items"]] == [local["id"]]
    scenario(configs, "fixed.yaml", {"fixed": remote["id"]})
    preview = await (await client.get(PREVIEW, params={"name": "fixed.yaml"})).json()
    assert preview["dataset"]["items"] == []
    response = await client.post(START, json={"config": "fixed.yaml", "parameters": {
        presets.BASE_URL: "http://fixture:8000", presets.MODEL: "chat",
        presets.SCHEDULER + "sweep/values": [1], presets.SCHEDULER + "stop/session_count": [1],
    }})
    assert response.status == 400
    assert "本地" in await response.text()
    assert path.read_text() == content


async def test_managed_selection_and_fixed_template_use_standard_pipeline(workspace, monkeypatch):
    client, configs, root = workspace
    saved = await save(client, registration())
    other = await save(client, registration("other", "sharegpt"))
    scenario(configs, "generic.yaml", {"accepts": ["openqa"]})
    scenario(configs, "fixed.yaml", {"fixed": saved["id"], "source": "test"})

    selected = await (await client.get(PREVIEW, params={"name": "generic.yaml"})).json()
    assert [item["id"] for item in selected["dataset"]["items"]] == [saved["id"]]
    assert presets.DATASET not in selected["fields"]
    assert selected["dataset"]["items"][0]["default_source"] == "train"
    fixed = await (await client.get(PREVIEW, params={"name": "fixed.yaml"})).json()
    assert fixed["dataset"]["fixed"] and fixed["dataset"]["items"][0]["default_source"] == "test"

    rendered = []
    spawn = asyncio.create_subprocess_exec

    async def process(*args, **kwargs):
        rendered.append(yaml.safe_load(Path(args[args.index("run") + 1]).read_text()))
        return await spawn(sys.executable, "-S", "-c", "pass", stdout=kwargs["stdout"])

    monkeypatch.setattr(asyncio, "create_subprocess_exec", process)
    parameters = {presets.BASE_URL: "http://fixture:8000", presets.MODEL: "chat",
                  presets.SCHEDULER + "sweep/values": [1],
                  presets.SCHEDULER + "stop/session_count": [10]}
    request = {"config": "generic.yaml", "parameters": parameters}
    for dataset in (
        {"id": other["id"], "revision": other["revision"]},
        {"id": saved["id"], "revision": "0" * 64},
        {"id": saved["id"], "revision": saved["revision"], "source": "absent"},
    ):
        response = await client.post(START, json=request | {"dataset": dataset})
        assert response.status in {400, 409}, await response.text()
    assert not rendered and not list(root.glob("runs/run-*"))

    chosen = {"id": saved["id"], "revision": saved["revision"], "source": "test"}
    for name, dataset in (("generic.yaml", chosen), ("fixed.yaml", {"revision": saved["revision"]})):
        response = await client.post(START, json={"config": name, "parameters": parameters, "dataset": dataset})
        assert response.status == 200, await response.text()
        result = await response.json()
        actual = rendered[-1]
        assert "workbench" not in actual
        assert actual["pipeline"]["normalization"]["plugin"] == "openqa"
        expected_path = str(configs.parent / "datasets/qa/test/rows.jsonl")
        assert actual["pipeline"]["loader"] == {
            "plugin": "hf-datasets",
            "settings": {"dataset": "json", "split": "train", "data_files": [expected_path], "batch_rows": 16},
        }
        record = task_records.read_record(root / "runs" / result["id"])
        assert record["dataset"]["id"] == saved["id"]
        assert record["dataset"]["revision"] == saved["revision"]
        assert record["dataset"]["source"] == "test"
        assert record["dataset"]["loader"] == actual["pipeline"]["loader"]


@pytest.mark.parametrize("fixed", [False, True], ids=["at-most", "fixed"])
async def test_registered_dataset_runs_the_real_cli_and_reads_only_the_selected_range(workspace, fixed):
    client, configs, root = workspace
    requested = []

    async def completion(request):
        body = await request.json()
        requested.append((body["messages"], body["max_tokens"], body["ignore_eos"]))
        return web.json_response({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": 4, "completion_tokens": 1024 if fixed else 1}})

    for scope in ("train", "test"):
        rows = [{"question": f"{scope} {i}?", "chatgpt_answers": ["ok"], "input_tokens": 4, "output_tokens": i}
                for i in (1, 2)]
        (configs.parent / f"datasets/qa/{scope}/rows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    registered = await save(client, registration())
    model = web.Application()
    model.router.add_post("/v1/chat/completions", completion)
    async with TestServer(model) as service:
        scene = yaml.safe_load(SCENE.read_text())
        scene["observation"] = {"enabled": False}
        scene["pipeline"]["executor"]["settings"]["stream"] = False
        scene["pipeline"]["saver"]["settings"]["path"] = str(root / "unused.sqlite")
        content = yaml.safe_dump(scene, sort_keys=False)
        result = await client.post("/api/control/upload", json={"name": "managed.yaml", "content": content})
        assert result.status == 200, await result.text()
        prefix = "/hooks/events/trial.before_start/0/settings/parameters/"
        params = {presets.BASE_URL: str(service.make_url("")), presets.MODEL: "fixture",
                  prefix + "max_tokens": "1K", prefix + "ignore_eos": fixed,
                  presets.SCHEDULER + "sweep/values": [1], presets.SCHEDULER + "stop/session_count": [2]}
        selection = {"id": registered["id"], "revision": registered["revision"], "source": "test"}
        response = await client.post(START, json={"config": "managed.yaml", "parameters": params,
                                                "dataset": selection, "options": SWEEP_OUTPUT})
        assert response.status == 200, await response.text()
        identifier = (await response.json())["id"]
        directory = root / "runs" / identifier
        async with asyncio.timeout(30):
            while (record := task_records.read_record(directory))["status"] not in {"succeeded", "failed", "cancelled"}:
                await asyncio.sleep(0.05)
        assert record["status"] == "succeeded", (directory / "task.log").read_text()
        assert requested == [([{"role": "user", "content": f"test {i}?"}], 1024, fixed) for i in (1, 2)]
        from perf_benchmark.app.launch_record import LAUNCH_FILE
        launch_record = yaml.safe_load((directory / LAUNCH_FILE).read_text())
        assert launch_record["hooks"]["events"]["trial.before_start"][0]["settings"]["parameters"] == {
            "max_tokens": 1024, "ignore_eos": fixed,
        }
        visible = await (await client.get("/api/runs/" + identifier)).json()
        assert visible["items"][0]["dataset"]["source"] == "test"
