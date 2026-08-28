from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.application.run.run_service import HeadlessRunService
from perf_benchmark.cli.commands.tui import add_tui_parser, run_tui
from perf_benchmark.cli.errors import CliInputError
from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.tui import BenchTui, LaunchOptions, Phase
from perf_benchmark.tui.chrome import STARTUP_LOGO


EXAMPLE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "examples"
    / "full-independent-closed-loop-chat.yaml"
)
CONCURRENCY_SET = "activations.2.config.concurrency=4"


def _projection_result():
    summary = SimpleNamespace(
        window_metrics={
            "overall": {
                "offered": {"value": 42},
                "succeeded": {"value": 40},
                "failed": {"value": 2},
            }
        }
    )
    trial = SimpleNamespace(
        trial_id="trial-01",
        summary=summary,
        workload=SimpleNamespace(kind="closed-loop"),
    )
    return SimpleNamespace(
        run_id="run-tui",
        trials=(trial,),
        result_db=None,
        result_projection=object(),
        capacity_search=None,
    )


def _empty_result():
    trial = SimpleNamespace(trial_id="trial-01", summary=None, workload=None)
    return SimpleNamespace(
        run_id="run-tui",
        trials=(trial,),
        result_db=None,
        result_projection=None,
        capacity_search=None,
    )


@pytest.mark.asyncio
async def test_tui_prints_startup_logo_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("perf_benchmark.tui.chrome.terminal_unicode_ok", lambda: True)
    app = BenchTui()
    async with app.run_test(size=(200, 40)) as pilot:
        await pilot.pause(0.05)
        text = app.transcript_plain()
        assert text.startswith(STARTUP_LOGO)
        assert text.index("Tab completes /commands") > 0


def test_readme_logo_matches_tui_startup_logo() -> None:
    readme = Path(__file__).resolve().parents[1].joinpath("README.md").read_text(encoding="utf-8")
    assert STARTUP_LOGO in readme


@pytest.mark.asyncio
async def test_missing_yaml_stays_in_boot() -> None:
    app = BenchTui(launch=LaunchOptions(config="no-such-case.yaml"))
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.BOOT
        assert getattr(app.focused, "id", None) == "composer"
        assert "Result Projection" not in app.transcript_plain()


@pytest.mark.asyncio
async def test_example_yaml_with_set_overlay_reaches_ready() -> None:
    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE), sets=(CONCURRENCY_SET,)),
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.READY
        plan = app.plan_text()
        assert "concurrency: 4" in plan


@pytest.mark.asyncio
async def test_composer_run_with_injected_runner_reaches_summary() -> None:
    received = []
    release = asyncio.Event()

    async def runner(config, run_id=None):
        received.append(config)
        await release.wait()
        return _projection_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE), sets=(CONCURRENCY_SET,)),
        run_service=HeadlessRunService(runner),
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.READY
        await pilot.press(*"/run")
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase in {Phase.PREPARING, Phase.RUNNING}
        for _ in range(40):
            await pilot.pause(0.05)
            if app.phase == Phase.RUNNING:
                break
        assert app.phase == Phase.RUNNING
        release.set()
        for _ in range(40):
            await pilot.pause(0.05)
            if app.phase == Phase.SUMMARY:
                break
        assert app.phase == Phase.SUMMARY
        assert received, "Headless Run Service runner was not called"
        exposition = received[0].quality.observation_exposition
        assert exposition is not None
        assert exposition.host == "127.0.0.1"
        assert exposition.port == 9108
        text = app.transcript_plain()
        assert "Load Overview" in text
        assert "42" in text


@pytest.mark.asyncio
async def test_summary_without_projection_does_not_fake_percentiles() -> None:
    async def runner(config, run_id=None):
        return _empty_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE)),
        run_service=HeadlessRunService(runner),
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press(*"/run")
        await pilot.press("enter")
        for _ in range(40):
            await pilot.pause(0.05)
            if app.phase == Phase.SUMMARY:
                break
        assert app.phase == Phase.SUMMARY
        text = app.transcript_plain()
        assert "Result Projection" in text
        assert "Load Overview" not in text


def test_run_tui_fails_without_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    args = SimpleNamespace(config=str(EXAMPLE), set=[])
    with pytest.raises(CliInputError, match="TTY"):
        run_tui(args)


def test_add_tui_parser_exposes_config_and_set() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_tui_parser(subparsers)
    args = parser.parse_args(
        ["tui", "--config", "case.yaml", "--set", CONCURRENCY_SET]
    )
    assert args.command == "tui"
    assert args.config == "case.yaml"
    assert args.set == [CONCURRENCY_SET]


def test_runtime_wires_tui_and_fails_without_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    import perf_benchmark.cli.runtime as cli

    monkeypatch.setattr("perf_benchmark.cli.commands.tui._has_tty", lambda: False)
    assert cli.main(["tui", "--config", str(EXAMPLE)]) == 2


@pytest.mark.asyncio
async def test_composer_perf_benchmark_applies_direct_cli_concurrency() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        line = (
            f"/perf-benchmark --config {EXAMPLE} --workload.concurrency=4"
        )
        app.query_one("#composer").value = line
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert app.phase == Phase.READY
        assert "concurrency: 4" in app.plan_text() or "--workload.concurrency=4" in app.plan_text()
        assert app._effective is not None
        assert app._effective.trials.concurrencies == (4,)


@pytest.mark.asyncio
async def test_save_does_not_persist_process_local_exposition_overlay(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "no-expo.yaml"
    app = BenchTui(launch=LaunchOptions(config=str(EXAMPLE)))
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.READY
        app.query_one("#composer").value = f"/save {dest}"
        await pilot.press("enter")
        await pilot.pause(0.05)
    text = dest.read_text(encoding="utf-8")
    assert "observation_exposition" not in text
    assert "9108" not in text
    loaded = load_effective_config(dest)
    assert loaded.quality.observation_exposition is None


@pytest.mark.asyncio
async def test_console_reporter_does_not_paint_stdout_during_tui(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rich.console import Console as RichConsole

    from perf_benchmark.plugins.delivery.console_reporter import render as reporter_render

    constructed: list[bool] = []

    def tracking_console(*args, **kwargs):
        constructed.append(True)
        return RichConsole(*args, **kwargs)

    monkeypatch.setattr(reporter_render, "Console", tracking_console)

    async def runner(config, run_id=None):
        reporter_render.print_console_report(_projection_result(), config)
        return _projection_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE), sets=(CONCURRENCY_SET,)),
        run_service=HeadlessRunService(runner),
        bind_hook=lambda host, port: None,
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press(*"/run")
        await pilot.press("enter")
        for _ in range(40):
            await pilot.pause(0.05)
            if app.phase == Phase.SUMMARY:
                break
        assert app.phase == Phase.SUMMARY
        assert "Load Overview" in app.transcript_plain()
    assert constructed == []


def test_shipped_catalog_registers_zero_ui_plugins() -> None:
    from perf_benchmark.plugins.host.catalog import frozen_catalog

    installed = frozen_catalog().installed()
    assert installed
    assert all("ui" not in item.get("provides", ()) for item in installed)
