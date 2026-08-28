from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.tui import BenchTui, LaunchOptions, Phase


EXAMPLE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "examples"
    / "full-independent-closed-loop-chat.yaml"
)

CATALOG_PLUGINS = (
    "openai-messages-dataset",
    "selection",
    "fixed-concurrency",
    "openai-chat",
)


async def _finish_guided_wizard(pilot, app: BenchTui) -> None:
    for _ in range(40):
        if app.phase == Phase.READY:
            return
        picker = app.query_one("#picker")
        if picker.display:
            await pilot.press("1")
        else:
            await pilot.press("enter")
        await pilot.pause(0.05)
    raise AssertionError(f"guided config did not reach READY; phase={app.phase}")


@pytest.mark.asyncio
async def test_empty_enter_from_boot_starts_catalog_config() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.BOOT
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        picker = app.query_one("#picker")
        assert picker.display is True
        ids = list(app.wizard_picker_ids())
        assert ids
        assert "jsonl-dataset" not in ids
        assert "openai-messages-dataset" in ids


@pytest.mark.asyncio
async def test_minimal_wizard_produces_compiling_catalog_definition() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        await _finish_guided_wizard(pilot, app)
        assert app.phase == Phase.READY
        yaml_text = app.plan_text()
        for plugin in CATALOG_PLUGINS:
            assert f"plugin: {plugin}" in yaml_text
        assert "jsonl-dataset" not in yaml_text
        compiled = compile_mapping(yaml.safe_load(yaml_text))
        identities = {item["plugin"] for item in compiled.plugin_set}
        assert set(CATALOG_PLUGINS) <= identities


@pytest.mark.asyncio
async def test_save_writes_file_and_does_not_overwrite_opened_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await _finish_guided_wizard(pilot, app)
        dest = tmp_path / "guided.yaml"
        app.query_one("#composer").value = f"/save {dest}"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert dest.is_file()
        loaded = load_effective_config(dest)
        identities = {item["plugin"] for item in loaded.plugin_set}
        assert set(CATALOG_PLUGINS) <= identities

    opened = tmp_path / "opened.yaml"
    original = EXAMPLE.read_text(encoding="utf-8")
    opened.write_text(original, encoding="utf-8")
    loaded_app = BenchTui(launch=LaunchOptions(config=str(opened)))
    async with loaded_app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert loaded_app.phase == Phase.READY
        loaded_app.query_one("#composer").value = "/save"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert opened.read_text(encoding="utf-8") == original
        default_saved = tmp_path / "benchmark.yaml"
        if default_saved.is_file():
            assert default_saved.resolve() != opened.resolve()
        loaded_app.query_one("#composer").value = f"/save {opened}"
        await pilot.press("enter")
        await pilot.pause(0.05)
        saved = opened.read_text(encoding="utf-8")
        assert saved != original
        compile_mapping(yaml.safe_load(saved))


@pytest.mark.asyncio
async def test_edit_keeps_values_and_back_reverses_one_step() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await _finish_guided_wizard(pilot, app)
        yaml_before = app.plan_text()
        app.query_one("#composer").value = "/edit"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        await pilot.press("enter")
        await _finish_guided_wizard(pilot, app)
        assert app.phase == Phase.READY
        assert "plugin: openai-messages-dataset" in app.plan_text()
        assert yaml_before
        app.query_one("#composer").value = "/back"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
