"""Workbench registration remains the identity used by every formal result."""
from pathlib import Path
import json
from uuid import uuid4

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest
import yaml

from perf_benchmark.app.main import run_config, console_main
from perf_benchmark.app.task_records import write_record
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.hooks import HookRegistry, HookSpec
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/openqa-non-stream.yaml"


@pytest.mark.parametrize("managed", [True, False])
async def test_cli_output_identity(tmp_path, tokenizer_path, managed):
    task_id = "run-" + uuid4().hex
    name = "OpenQA · 同名场景 · " + task_id[4:12]
    directory = tmp_path / "runs" / task_id if managed else tmp_path
    directory.mkdir(parents=True, exist_ok=True)
    database = directory / "results.sqlite"
    if managed:
        write_record(directory, {"id": task_id, "name": name, "status": "running"})
    config = yaml.safe_load(EXAMPLE.read_text())
    config["run_id"] = "yaml-cannot-override-run-identity"
    config["hooks"] = {"events": {"run.completed": [{"hook": "lifecycle", "settings": {"output": "note.json"}}]}}
    config["pipeline"]["loader"]["settings"].update(data_files="data.jsonl", cache_dir=str(tmp_path / "cache"))
    config["pipeline"]["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    config["pipeline"]["selector"] = {"plugin": "all", "settings": {}}
    config["pipeline"]["scheduler"]["settings"]["stop"] = {"session_count": 1}
    config["pipeline"]["exporter"] = {"plugins": [{"plugin": plugin, "settings": {"output": f"configured-{plugin}"}}
                                                    for plugin in ("html", "shareable", "telemetry")]}
    (tmp_path / "data.jsonl").write_text(json.dumps(
        {"id": "one", "question": "hello", "human_answers": [], "chatgpt_answers": ["hello"]}) + "\n")

    async def complete(_request):
        return web.json_response({"choices": [{"message": {"content": "ok"}}],
                                  "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as model:
        config["pipeline"]["executor"]["settings"]["base_url"] = str(model.make_url("")).rstrip("/")
        path = tmp_path / "run.yaml"
        path.write_text(yaml.safe_dump(config))
        flags = {"task_id": task_id, "task_name": name} if managed else {}
        assert await run_config(path, database, **flags) == 0
    sql, parquet = SQLiteResultReader(database), SummaryReader(archive.archive_path(database))
    run_id, = sql.run_ids()
    assert run_id == task_id if managed else run_id != config["run_id"]
    for reader in (sql, parquet):
        assert reader.run_ids() == (run_id,)
        assert reader.run_record(run_id).name == (name if managed else config["name"])
    if managed:
        assert all((directory / filename).is_file() for filename in
                   ("report.html", "telemetry.json", "lifecycle.json", "shareable-report/report.html"))
        assert not list(tmp_path.glob("configured-*"))
        assert not (tmp_path / "note.json").exists()
    else:
        assert all((directory / filename).is_file() for filename in
                   ("results.sqlite.html", "configured-telemetry", "note.json", "configured-shareable/report.html"))


async def test_managed_hook_cannot_rename_registration(tmp_path):
    class Rename:
        async def handle(self, event, payload, ctx):
            return {"name": "renamed"}

    registry = HookRegistry()
    registry.register(HookSpec("rename", lambda _settings: Rename(), "rename"))
    config = yaml.safe_load(EXAMPLE.read_text())
    config["hooks"] = {"events": {"run.before_start": [{"hook": "rename"}]}}
    with pytest.raises(ValueError, match="cannot rename a registered task"):
        await Coordinator(hook_registry=registry).execute(config, base_dir=tmp_path, run_id="run-" + uuid4().hex)


def test_managed_cli_validates_registration_and_path_before_loading_yaml(tmp_path, capsys):
    identifier = "run-" + uuid4().hex
    directory = tmp_path / "runs" / identifier
    directory.mkdir(parents=True)
    database = directory / "results.sqlite"
    write_record(directory, {"id": identifier, "name": "expected", "status": "starting"})
    base = ["run", str(tmp_path / "missing.yaml"), "--task-id", identifier]
    for name, path in (("wrong", database), ("expected", tmp_path / "elsewhere.sqlite"), ("sk-secret123456", database)):
        assert console_main([*base, "--task-name", name, "--output-database", str(path)]) == 2
        error = capsys.readouterr().err
        assert "managed" in error and "missing.yaml" not in error and "sk-secret" not in error
    assert not database.exists()
    (directory / "report.html").symlink_to(tmp_path / "other.html")
    assert console_main([*base, "--task-name", "expected", "--output-database", str(database)]) == 2
    assert "unused at launch" in capsys.readouterr().err


def test_cleanup_cli_routes_managed_and_legacy_archives_once(tmp_path, monkeypatch, capsys):
    from perf_benchmark.app import task_retention

    identifier = "run-" + uuid4().hex
    for folder in ("runs/" + identifier, ".trash/" + identifier, "legacy"):
        (tmp_path / folder / "results.sqlite.archive").mkdir(parents=True)
    monkeypatch.setattr(task_retention, "cleanup_tasks", lambda _root: [{"id": identifier}])
    monkeypatch.setattr(archive, "cleanup", lambda directory: {"legacy": str(directory.relative_to(tmp_path))})
    assert console_main(["results", "cleanup", "--root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == [{"id": identifier}, {"legacy": "legacy/results.sqlite.archive"}]
    assert console_main(["results", "cleanup", "--root", str(tmp_path / "runs" / identifier)]) == 2
