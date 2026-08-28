"""Typing / in the composer opens the built-in command list."""

from __future__ import annotations

import pytest
from textual.widgets import OptionList

from perf_benchmark.tui import BenchTui, Phase
from perf_benchmark.tui.chrome import ComposerInput
from perf_benchmark.tui.completion import (
    SLASH_COMMANDS,
    composer_slash_command,
    slash_skills_matching,
)


def _picker_text(app: BenchTui) -> str:
    picker = app.query_one("#picker", OptionList)
    return "\n".join(
        str(picker.get_option_at_index(i).prompt) for i in range(picker.option_count)
    )


def test_slash_skills_matching_lists_every_builtin_on_slash() -> None:
    names = [cmd for cmd, _meaning in slash_skills_matching("/")]
    assert names == list(SLASH_COMMANDS)
    assert "/run" in names
    assert "/perf-benchmark" in names
    assert slash_skills_matching("/r") == (("/run", "start Headless Run Service"),)
    assert slash_skills_matching("/save path") == ()


def test_composer_slash_command_rejects_unix_absolute_paths() -> None:
    assert composer_slash_command("/back") == "/back"
    assert composer_slash_command("/help") == "/help"
    assert composer_slash_command("/save") == "/save"
    assert composer_slash_command("/save /tmp/bench.yaml") == "/save"
    assert composer_slash_command("/perf-benchmark --config case.yaml") == "/perf-benchmark"
    assert composer_slash_command("/Users/zcw/Downloads/open_qa.jsonl") is None
    assert composer_slash_command("/tmp/data.jsonl") is None
    assert composer_slash_command("/run/data.jsonl") is None


@pytest.mark.asyncio
async def test_typing_slash_opens_builtin_command_picker() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.BOOT
        await pilot.press("/")
        await pilot.pause(0.05)
        picker = app.query_one("#picker", OptionList)
        assert picker.display is True
        assert list(app.wizard_picker_ids()) == list(SLASH_COMMANDS)
        text = _picker_text(app)
        for cmd in SLASH_COMMANDS:
            assert cmd in text
        assert "Headless Run Service" in text
        assert "Direct CLI" in text


@pytest.mark.asyncio
async def test_slash_picker_filters_and_digit_selects() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("/")
        await pilot.press("r")
        await pilot.pause(0.05)
        assert list(app.wizard_picker_ids()) == ["/run"]
        await pilot.press("1")
        await pilot.pause(0.05)
        assert "Benchmark Definition" in app.transcript_plain()
        assert app.query_one("#picker", OptionList).display is False


@pytest.mark.asyncio
async def test_slash_picker_overlays_guided_config() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        assert "openai-messages-dataset" in app.wizard_picker_ids()
        composer = app.query_one("#composer", ComposerInput)
        app.set_focus(composer)
        await pilot.pause(0.05)
        await pilot.press("/")
        await pilot.pause(0.05)
        ids = list(app.wizard_picker_ids())
        assert ids == list(SLASH_COMMANDS)
        assert "/back" in ids
        assert "/new" in ids
        text = _picker_text(app)
        assert "/back" in text
        assert "guided step" in text
