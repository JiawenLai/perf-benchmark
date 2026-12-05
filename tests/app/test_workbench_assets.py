import asyncio
from aiohttp import FormData, MultipartWriter
from aiohttp.test_utils import TestClient, TestServer
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
import yaml

from perf_benchmark.app import task_records, workbench_presets
from perf_benchmark.app.control import CONTROL
from perf_benchmark.app.results import create_app


def _upload(name, files):
    body = FormData()
    body.add_field("manifest", json.dumps({"name": name, "files": list(files)}))
    for filename, content in files.items():
        body.add_field("files", content, filename=filename.split("/")[-1], content_type="application/octet-stream")
    return body


@pytest.fixture
async def catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(workbench_presets, "WORK", tmp_path)
    for directory in ("datasets", "tokenizer"):
        (tmp_path / directory).mkdir()
    (tmp_path / "file-picker.yaml").write_bytes(Path("tests/fixtures/workbench/assets/file-picker.yaml").read_bytes())
    async with TestClient(TestServer(create_app(tmp_path, config_root=tmp_path))) as client:
        yield client, tmp_path


async def test_dataset_catalog_describes_files_and_saved_directories(catalog):
    client, workspace = catalog
    root = workspace / "datasets"
    (root / "sample.JSONL").write_text("{}\n")
    (root / "uploaded").mkdir()
    (root / "uploaded" / "questions.tsv").write_text("question\tanswer\n")
    (root / "mixed.jsonl").mkdir()
    (root / "mixed.jsonl" / "train.jsonl").touch()
    (root / "mixed.jsonl" / "test.jsonl").touch()
    (root / "saved").mkdir()
    (root / "saved" / "dataset_dict.json").write_text('{"splits":["test"]}')
    (root / "unsplit").mkdir()
    for marker in ("state.json", "dataset_info.json"):
        (root / "unsplit" / marker).write_text("{}")
    response = await client.get("/api/control/assets/datasets")
    assert (await response.json())["items"] == [
        {"name": "mixed.jsonl"},
        {"name": "sample.JSONL", "file": ".", "format": "json"},
        {"name": "saved", "format": "saved", "partitions": ["test"]},
        {"name": "unsplit", "format": "saved", "partitions": []},
        {"name": "uploaded", "file": "questions.tsv", "format": "csv"},
    ]


@pytest.mark.parametrize(("kind", "directory", "name", "files"), [
    ("datasets", "datasets", "openqa", {
        "train/rows.jsonl": b'{"id":1}\n' * 500,
        "test/rows.jsonl": b'{"id":2}\n',
    }),
    ("tokenizers", "tokenizer", "Qwen/Example", {"tokenizer.json": b"{}", "tokenizer_config.json": b"{}"}),
])
async def test_asset_upload_catalog_launch_choices_and_delete(catalog, kind, directory, name, files):
    client, workspace = catalog
    url = f"/api/control/assets/{kind}"
    response = await client.post(url + "/upload", data=_upload(name, files))
    assert response.status == 200, await response.text()
    target = workspace / directory / name
    for file, content in files.items():
        assert (target / file).read_bytes() == content
    payload = await (await client.get(url)).json()
    assert payload["root"] == str(workspace / directory)
    assert {row["name"] for row in payload["items"]} == {name}
    scenario = "file-picker.yaml" if kind == "datasets" else "preset:05-random-single"
    response = await client.get("/api/control/config", params={"name": scenario})
    fields = (await response.json())["fields"]
    key = workbench_presets.DATASET if kind == "datasets" else "/generate_dataset/model/path"
    values = {choice["value"] for choice in fields[key]["choices"]}
    assert values == ({"openqa/train/rows.jsonl", "openqa/test/rows.jsonl"} if kind == "datasets" else {name})
    response = await client.post(url + "/upload", data=_upload(name, files))
    assert response.status == 409
    response = await client.post(url + "/delete", json={"name": name})
    assert response.status == 200, await response.text()
    assert not target.exists()
    assert (await (await client.get(url)).json())["items"] == []


async def test_asset_upload_rejects_cross_origin_invalid_paths_and_unrecognized_assets(catalog):
    client, workspace = catalog
    url = "/api/control/assets/datasets"
    for name, filename in (("../escape", "file.jsonl"), ("escape", "../file.jsonl"), ("escape", "/outside.jsonl")):
        response = await client.post(url + "/upload", data=_upload(name, {filename: b"{}"}))
        assert response.status == 400
    response = await client.post(url + "/upload", data=_upload("bad", {"readme.txt.exe": b"none"}))
    assert response.status == 400
    response = await client.post(url + "/upload", data=_upload("data", {"rows.jsonl": b"{}"}),
                                 headers={"Origin": "https://elsewhere.example"})
    assert response.status == 403
    assert list((workspace / "datasets").glob(".upload-*")) == []
    outside = workspace / "outside"
    outside.mkdir()
    (workspace / "datasets" / "escape").symlink_to(outside)
    response = await client.post(url + "/delete", json={"name": "escape"})
    assert response.status in {400, 404}
    assert outside.is_dir()


async def test_failed_uploads_and_active_tasks_leave_existing_assets_intact(catalog, monkeypatch):
    from perf_benchmark.app import workbench_assets

    client, workspace = catalog
    url = "/api/control/assets/datasets"
    response = await client.post(url + "/upload", data=_upload("safe", {"rows.jsonl": b"{}\n"}))
    assert response.status == 200
    monkeypatch.setattr(workbench_assets, "MAX_BYTES", 2)
    response = await client.post(url + "/upload", data=_upload("large", {"rows.jsonl": b"{}\n"}))
    assert response.status == 413
    assert not (workspace / "datasets/large").exists()
    assert list((workspace / "datasets").glob(".upload-*")) == []
    jobs = client.server.app[CONTROL].jobs
    jobs["active"] = {"process": SimpleNamespace(returncode=None)}
    try:
        response = await client.post(url + "/delete", json={"name": "safe"})
        assert response.status == 409
        assert (workspace / "datasets/safe/rows.jsonl").read_bytes() == b"{}\n"
    finally:
        del jobs["active"]
    directory = client.server.app[CONTROL].result_root / "runs" / ("run-" + "a" * 32)
    directory.mkdir(parents=True)
    task_records.write_record(directory, {"id": directory.name, "status": "starting"})
    response = await client.post(url + "/delete", json={"name": "safe"})
    assert response.status == 409
    assert (workspace / "datasets/safe/rows.jsonl").read_bytes() == b"{}\n"


async def test_interrupted_upload_removes_staging(catalog):
    client, workspace = catalog
    gate = asyncio.Event()

    async def file_chunks():
        yield b'{"id":1}\n' * 200000
        await gate.wait()

    with MultipartWriter("form-data") as body:
        manifest = body.append(json.dumps({"name": "interrupted", "files": ["rows.jsonl"]}))
        manifest.set_content_disposition("form-data", name="manifest")
        file = body.append(file_chunks())
        file.set_content_disposition("form-data", name="files", filename="rows.jsonl")
    request = asyncio.create_task(client.post("/api/control/assets/datasets/upload", data=body))
    dataset_dir = workspace / "datasets"
    try:
        async with asyncio.timeout(4):
            while not any(path.stat().st_size for path in dataset_dir.glob(".upload-*/rows.jsonl")):
                await asyncio.sleep(0.02)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        async with asyncio.timeout(4):
            while any(dataset_dir.glob(".upload-*")):
                await asyncio.sleep(0.02)
        assert not (dataset_dir / "interrupted").exists()
    finally:
        gate.set()
        if not request.done():
            await request


async def test_recursive_scenario_offers_nested_directories_without_mixing_splits(catalog):
    client, workspace = catalog
    url = "/api/control/assets/datasets/upload"
    for name, paths in (("nested", ["folder/deeper/rows.jsonl"]),
                        ("split", ["train/shards/rows.jsonl", "test/shards/rows.jsonl"])):
        response = await client.post(url, data=_upload(name, {path: b"{}\n" for path in paths}))
        assert response.status == 200, await response.text()
    scene = yaml.safe_load((workspace / "file-picker.yaml").read_text())
    ordinary = await client.get("/api/control/config", params={"name": "file-picker.yaml"})
    assert (await ordinary.json())["fields"][workbench_presets.DATASET]["choices"] == []
    scene["pipeline"]["loader"]["settings"]["recursive"] = True
    (workspace / "recursive.yaml").write_text(yaml.safe_dump(scene))
    response = await client.get("/api/control/config", params={"name": "recursive.yaml"})
    field = (await response.json())["fields"][workbench_presets.DATASET]
    assert "递归" in field["hint"]
    assert {choice["value"] for choice in field["choices"]} == {"nested", "split/train", "split/test"}
