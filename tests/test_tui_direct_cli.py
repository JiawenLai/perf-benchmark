"""TUI argv and composer share contract-path Direct CLI with `run`."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from perf_benchmark.cli.direct_config import parse_direct_cli_tokens
from perf_benchmark.config.loader import load_benchmark
from perf_benchmark.tui import BenchTui, LaunchOptions, Phase
from perf_benchmark.tui.chrome import ComposerInput
from perf_benchmark.tui.completion import (
    composer_completion_lines,
    direct_cli_completion_flags,
)
from perf_benchmark.tui.definition import load_tui_definition, parse_composer_perf_benchmark

EXAMPLE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "examples"
    / "full-independent-closed-loop-chat.yaml"
)


def test_tui_direct_cli_matches_run_compiler() -> None:
    tokens = ("--workload.concurrency=8",)
    tui = load_tui_definition(EXAMPLE, direct_tokens=tokens)
    run = load_benchmark(
        EXAMPLE,
        direct_overrides=parse_direct_cli_tokens(tokens),
    )
    assert tui.config.workload.trials.concurrencies == run.workload.trials.concurrencies == (8,)


def test_composer_protocol_base_url_is_direct_cli() -> None:
    opts = parse_composer_perf_benchmark(
        f"/perf-benchmark --config {EXAMPLE} --protocol.base-url=http://example.test:9"
    )
    loaded = load_tui_definition(opts.config, opts.sets, opts.direct_tokens)
    assert str(loaded.config.protocol.target.base_url) == "http://example.test:9"


def test_tab_completes_schema_path_after_plugin_identity() -> None:
    loaded = load_tui_definition(EXAMPLE)
    flags = direct_cli_completion_flags(loaded.config)
    assert "--workload.concurrency" in flags
    assert "--protocol.base-url" in flags
    lines = composer_completion_lines("/perf-benchmark --workload.con", flags)
    assert lines == ["/perf-benchmark --workload.concurrency"]
    before = composer_completion_lines(
        "/perf-benchmark --dataset-pl", direct_cli_completion_flags()
    )
    assert before == ["/perf-benchmark --dataset-plugin"]
    unknown = composer_completion_lines(
        "/perf-benchmark --workload.con", direct_cli_completion_flags()
    )
    assert "/perf-benchmark --workload.concurrency" not in unknown


@pytest.mark.asyncio
async def test_tui_argv_and_tab_complete_contract_paths() -> None:
    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE), direct_tokens=("--workload.concurrency=6",))
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.READY
        assert app._effective is not None
        assert app._effective.workload.trials.concurrencies == (6,)
        composer = app.query_one("#composer", ComposerInput)
        composer.value = "/perf-benchmark --protocol.base"
        composer.action_complete()
        assert composer.value == "/perf-benchmark --protocol.base-url"


@pytest.mark.asyncio
async def test_composer_rejects_dataset_profile_and_private_flags() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        app.query_one(
            "#composer"
        ).value = f"/perf-benchmark --config {EXAMPLE} --dataset-profile=openai-chat"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.BOOT
        assert "dataset-profile" in app.transcript_plain().casefold()
        app.query_one(
            "#composer"
        ).value = f"/perf-benchmark --config {EXAMPLE} --concurrency 8,16,32"
        await pilot.press("enter")
        await pilot.pause(0.05)
        text = app.transcript_plain().casefold()
        assert "concurrency" in text
        assert app.phase == Phase.BOOT


@pytest.mark.asyncio
async def test_save_persists_direct_cli_overlay_not_commented_tokens(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "overlaid.yaml"
    app = BenchTui(
        launch=LaunchOptions(
            config=str(EXAMPLE),
            direct_tokens=("--workload.concurrency=9",),
        )
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.READY
        assert "concurrency: 9" in app.plan_text()
        app.query_one("#composer").value = f"/save {dest}"
        await pilot.press("enter")
        await pilot.pause(0.05)
    saved = dest.read_text(encoding="utf-8")
    assert "# Direct CLI" not in saved
    loaded = load_benchmark(dest)
    assert loaded.workload.trials.concurrencies == (9,)
    assert yaml.safe_load(saved)["plugins"][2]["config"]["concurrency"] == 9
