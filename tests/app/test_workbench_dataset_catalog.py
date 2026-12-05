import asyncio
import json
from pathlib import Path
import shutil
import sys

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest
import yaml

from perf_benchmark.app import task_records, workbench_presets as presets
from perf_benchmark.app.control import CONTROL
from perf_benchmark.app.results import create_app


SCENE = Path("examples/workbench/01-sweep-single-openqa.yaml")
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
    config = yaml.safe_load(SCENE.read_text())
    config["workbench"] = {"dataset": policy}
    config["pipeline"]["loader"]["settings"] = {"batch_rows": 16}
    del config["pipeline"]["normalization"]["plugin"]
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


async def test_registered_dataset_runs_the_real_cli_and_reads_only_the_selected_range(workspace):
    client, configs, root = workspace
    requested = []

    async def completion(request):
        requested.append((await request.json())["messages"][0]["content"])
        return web.json_response({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": 4, "completion_tokens": 1}})

    for scope in ("train", "test"):
        (configs.parent / f"datasets/qa/{scope}/rows.jsonl").write_text(
            '{"question":"' + scope + '","chatgpt_answers":["ok"],"input_tokens":4,"output_tokens":1}\n'
        )
    registered = await save(client, registration())
    model = web.Application()
    model.router.add_post("/v1/chat/completions", completion)
    async with TestServer(model) as service:
        scene = yaml.safe_load(Path("examples/workbench/14-catalog-single-turn.yaml").read_text())
        scene["observation"] = {"enabled": False}
        scene["pipeline"]["executor"]["settings"]["stream"] = False
        scene["pipeline"]["saver"]["settings"]["path"] = str(root / "unused.sqlite")
        content = yaml.safe_dump(scene)
        result = await client.post("/api/control/upload", json={"name": "managed.yaml", "content": content})
        assert result.status == 200, await result.text()
        params = {presets.BASE_URL: str(service.make_url("")), presets.MODEL: "fixture",
                  presets.SCHEDULER + "sweep/values": [1], presets.SCHEDULER + "stop/session_count": [1]}
        selection = {"id": registered["id"], "revision": registered["revision"], "source": "test"}
        response = await client.post(START, json={"config": "managed.yaml", "parameters": params, "dataset": selection})
        assert response.status == 200, await response.text()
        identifier = (await response.json())["id"]
        directory = root / "runs" / identifier
        async with asyncio.timeout(30):
            while (record := task_records.read_record(directory))["status"] not in {"succeeded", "failed", "cancelled"}:
                await asyncio.sleep(0.05)
        assert record["status"] == "succeeded", (directory / "task.log").read_text()
        assert requested == ["test"]
        visible = await (await client.get("/api/runs/" + identifier)).json()
        assert visible["items"][0]["dataset"]["source"] == "test"
