import json
from pathlib import Path
import sqlite3

import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.core.lifecycle import (
    RUN_BEFORE_START, RUN_COMPLETED, TRIAL_COMPLETED, LifecycleEvent,
)
from perf_benchmark.core.models import Run
from perf_benchmark.hooks.lifecycle import MOUNT, parse_settings, project_note, write_note
from perf_benchmark.pipeline.hooks import HookContext, create_registry
from perf_benchmark.plugins import create_registry as create_stage_registry
from perf_benchmark.runtime.events import EventDispatcher

ROOT = Path(__file__).resolve().parents[2]
SECRET = "PRIVATE_BODY"


def test_lifecycle_parser_rejects_unknown_fields_and_invalid_paths():
    assert parse_settings({}) == {"output": "lifecycle.json"}
    assert parse_settings({"output": "notes/run.json"}) == {"output": "notes/run.json"}
    with pytest.raises(ValueError, match="unknown lifecycle hook settings"):
        parse_settings({"output": "note.json", "name": "changed", "metadata": {}})
    with pytest.raises(ValueError, match="nonempty path"):
        parse_settings({"output": "  "})
    with pytest.raises(ValueError, match="nonempty path"):
        parse_settings({"output": 1})


@pytest.mark.parametrize("filename", ["results.db", "results.sqlite3", "results", "results.json"])
async def test_lifecycle_preserves_existing_database(tmp_path, filename):
    path = tmp_path / filename
    with sqlite3.connect(path) as database:
        database.execute("CREATE TABLE truth(value INTEGER)")
        database.execute("INSERT INTO truth VALUES (7)")
    before = path.read_bytes()
    run = Run(name="protected-result")
    dispatcher = EventDispatcher(
        run, create_registry(),
        {"events": {RUN_COMPLETED: [{
            "hook": "lifecycle", "mode": "background", "settings": {"output": filename},
        }]}},
        HookContext(run.id, run.name, tmp_path),
    )
    await dispatcher.emit(RUN_COMPLETED, stage="coordinator", data={"status": "succeeded"})
    await dispatcher.close()

    assert path.read_bytes() == before
    with sqlite3.connect(path) as database:
        assert database.execute("SELECT value FROM truth").fetchone() == (7,)
    assert run.handler_failure_count == 1
    assert list(tmp_path.glob(".lifecycle-*")) == []


@pytest.mark.parametrize("existing", ["note", "symlink", "dangling-symlink"])
async def test_lifecycle_never_replaces_an_existing_output(tmp_path, existing):
    path = tmp_path / "note.json"
    target = tmp_path / "target"
    if existing == "note":
        path.write_text('{"mount":"hooks.lifecycle","run_id":"previous"}')
    else:
        if existing == "symlink":
            target.write_text("retained")
        path.symlink_to(target)
    before = path.read_bytes() if path.exists() else None
    run = Run(name="protected-output")
    dispatcher = EventDispatcher(
        run, create_registry(),
        {"events": {RUN_COMPLETED: [{
            "hook": "lifecycle", "mode": "background", "settings": {"output": "note.json"},
        }]}},
        HookContext(run.id, run.name, tmp_path),
    )
    await dispatcher.emit(RUN_COMPLETED, data={"status": "succeeded"})
    await dispatcher.close()

    assert run.handler_failure_count == 1
    if existing == "dangling-symlink":
        assert not target.exists()
    else:
        assert path.read_bytes() == before
    if existing != "note":
        assert path.is_symlink()
    assert list(tmp_path.glob(".lifecycle-*")) == []


def test_lifecycle_publish_does_not_replace_a_concurrent_file(tmp_path, monkeypatch):
    import perf_benchmark.hooks.lifecycle as lifecycle

    path = tmp_path / "note.json"
    original = lifecycle.NamedTemporaryFile

    def concurrent_output(*args, **kwargs):
        path.write_bytes(b"concurrent result")
        return original(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "NamedTemporaryFile", concurrent_output)
    with pytest.raises(FileExistsError):
        write_note({"mount": MOUNT}, path)
    assert path.read_bytes() == b"concurrent result"
    assert list(tmp_path.glob(".lifecycle-*")) == []


def test_lifecycle_is_in_the_hook_catalog():
    registry = create_registry()
    assert registry.names() == ("lifecycle", "request-parameters")
    hook = registry.create("lifecycle", {})
    assert hook.output == "lifecycle.json"
    with pytest.raises(ValueError, match="unknown lifecycle hook settings"):
        registry.create("lifecycle", {"request_parameters": {"temperature": 0.1}})


async def test_lifecycle_writes_run_completed_snapshot_without_extra_data(tmp_path):
    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        create_registry(),
        {"events": {RUN_COMPLETED: [{
            "hook": "lifecycle",
            "mode": "background",
            "settings": {"output": "results/lifecycle-note.json"},
        }]}},
        HookContext(run.id, run.name, tmp_path),
    )
    returned = await dispatcher.emit(
        RUN_COMPLETED,
        stage="coordinator",
        data={
            "status": "succeeded",
            "api_key": SECRET,
            "messages": [{"content": SECRET}],
            "error": SECRET,
        },
    )
    await dispatcher.close()

    assert returned is None
    assert run.status == "pending"
    assert run.artifacts == {}
    assert run.handler_failure_count == 0
    assert set(run.event_counts) == {RUN_COMPLETED}
    path = tmp_path / "results" / "lifecycle-note.json"
    text = path.read_text(encoding="utf-8")
    note = json.loads(text)
    assert SECRET not in text
    assert set(note) == {"mount", "event", "run_id", "stage", "at", "at_ns", "status"}
    assert note["mount"] == MOUNT
    assert note["event"] == RUN_COMPLETED
    assert note["run_id"] == run.id
    assert note["stage"] == "coordinator"
    assert note["status"] == "succeeded"
    assert isinstance(note["at"], str) and note["at"]
    assert isinstance(note["at_ns"], int) and not isinstance(note["at_ns"], bool)


async def test_lifecycle_failure_stays_on_the_background_hook(tmp_path):
    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        create_registry(),
        {"events": {TRIAL_COMPLETED: [{"hook": "lifecycle", "settings": {}}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    await dispatcher.emit(TRIAL_COMPLETED, stage="scheduler", data={"status": "succeeded"})
    await dispatcher.close()

    assert run.status == "pending"
    assert run.artifacts == {}
    assert run.handler_failure_count == 1
    assert set(run.event_counts) == {TRIAL_COMPLETED, "handler.failed"}
    assert list(tmp_path.rglob("*.json")) == []


async def test_lifecycle_refuses_inline_mutation(tmp_path):
    run = Run(name="hook")
    original = {"name": "kept", "metadata": {"tag": "kept"}}
    dispatcher = EventDispatcher(
        run,
        create_registry(),
        {"events": {RUN_BEFORE_START: [{
            "hook": "lifecycle",
            "settings": {"output": "note.json"},
        }]}},
        HookContext(run.id, run.name, tmp_path),
    )
    with pytest.raises(ValueError, match="run.completed"):
        await dispatcher.emit(RUN_BEFORE_START, original)
    await dispatcher.close()

    assert original == {"name": "kept", "metadata": {"tag": "kept"}}
    assert run.status == "pending"
    assert run.handler_failure_count == 1
    assert not (tmp_path / "note.json").exists()


def test_project_note_keeps_only_status():
    event = LifecycleEvent(
        name=RUN_COMPLETED, at="2026-10-18T00:00:00+00:00", at_ns=7,
        run_id="run-1", stage="coordinator",
    )
    note = project_note(event, {
        "name": RUN_COMPLETED,
        "run_id": "run-1",
        "stage": "coordinator",
        "at": event.at,
        "at_ns": 7,
        "data": {"status": "succeeded", "prompt": SECRET},
    })
    assert note["status"] == "succeeded"
    assert SECRET not in note.values()
    with pytest.raises(ValueError, match="data.status"):
        project_note(event, {
            "name": RUN_COMPLETED,
            "run_id": "run-1",
            "stage": "coordinator",
            "at": event.at,
            "at_ns": 7,
            "data": {"prompt": SECRET},
        })


async def test_observe_example_wires_the_lifecycle_hook(tmp_path):
    config, _base = load_config(ROOT / "examples" / "hooks" / "observe.yaml")
    binding = config["hooks"]["events"][RUN_COMPLETED][0]
    assert binding == {
        "hook": "lifecycle",
        "mode": "background",
        "settings": {"output": "results/lifecycle-note.json"},
    }
    create_stage_registry().bind_pipeline(config["pipeline"])
    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, create_registry(), config["hooks"], HookContext(run.id, run.name, tmp_path),
    )
    await dispatcher.emit(RUN_COMPLETED, stage="coordinator", data={"status": "succeeded"})
    await dispatcher.close()
    note = json.loads((tmp_path / "results" / "lifecycle-note.json").read_text(encoding="utf-8"))
    assert note["mount"] == MOUNT
    assert note["event"] == RUN_COMPLETED
    assert note["status"] == "succeeded"
    assert note["run_id"] == run.id
