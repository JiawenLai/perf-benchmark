from __future__ import annotations

from pathlib import Path

from typing import Literal

import pytest
import yaml
from pydantic import PositiveInt

from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.core.models import ArrivalKind
from perf_benchmark.tui import BenchTui, LaunchOptions, Phase
from perf_benchmark.tui.chrome import ComposerInput
from perf_benchmark.tui.wizard import (
    DEFAULT_DATASET_PATH,
    WizardState,
    WizardStep,
    apply_wizard_value,
    catalog_dataset_plugin,
    first_invalid_wizard_index,
    looks_like_source_locator,
    options_matching,
    parse_delivery_choice,
    pick_option_label,
    pick_option_text,
    render_wizard_ask,
    schema_choice_options,
    validate_wizard_value,
    wizard_steps,
)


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
            if app._current_step().multi:
                await pilot.press("enter")
            else:
                await pilot.press("1")
        else:
            await pilot.press("enter")
        await pilot.pause(0.05)
    raise AssertionError(f"guided config did not reach READY; phase={app.phase}")


async def _reach_wizard_step(pilot, app: BenchTui, step_id: str) -> None:
    if app.phase == Phase.BOOT:
        await pilot.press("enter")
        await pilot.pause(0.05)
    for _ in range(40):
        if app.phase != Phase.CONFIG:
            raise AssertionError(f"left CONFIG before {step_id}; phase={app.phase}")
        if app._current_step().id == step_id:
            return
        picker = app.query_one("#picker")
        if picker.display:
            if app._current_step().multi:
                await pilot.press("enter")
            else:
                await pilot.press("1")
        else:
            await pilot.press("enter")
        await pilot.pause(0.05)
    raise AssertionError(f"did not reach {step_id}")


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


def test_options_matching_ranks_prefix_then_substring() -> None:
    options = (
        ("openai-messages-dataset", "provides dataset [recommended]"),
        ("alpaca-dataset", "provides dataset"),
        ("longalpaca-dataset", "provides dataset"),
        ("gsm8k-dataset", "provides dataset"),
    )
    assert options_matching("", options) == options
    assert [item[0] for item in options_matching("alpaca", options)] == [
        "alpaca-dataset",
        "longalpaca-dataset",
    ]
    assert [item[0] for item in options_matching("GSM", options)] == ["gsm8k-dataset"]
    assert options_matching("nope", options) == ()
    assert [item[0] for item in options_matching("recommended", options)] == [
        "openai-messages-dataset",
    ]


def test_catalog_dataset_plugin_resolves_profile_from_installed_plugins() -> None:
    assert catalog_dataset_plugin("openqa") == "openqa-dataset"
    assert catalog_dataset_plugin("openqa-dataset") == "openqa-dataset"
    assert catalog_dataset_plugin("not-a-plugin") is None
    assert pick_option_label("openqa-dataset") == "openqa"
    assert pick_option_text("openqa-dataset", "profile openqa [recommended]") == (
        "openqa  —  openqa-dataset [recommended]"
    )


def test_options_matching_finds_dataset_profile_label() -> None:
    options = wizard_steps(WizardState())[0].options
    assert [item[0] for item in options_matching("openqa", options)] == ["openqa-dataset"]


def test_schema_choice_options_reads_plugin_annotations() -> None:
    closed = schema_choice_options(Literal["round-robin", "random"])
    assert closed is not None
    options, allow_custom = closed
    assert allow_custom is False
    assert [item[0] for item in options] == ["round-robin", "random"]
    mixed = schema_choice_options(PositiveInt | Literal["unlimited"])
    assert mixed is not None
    mixed_opts, mixed_custom = mixed
    assert mixed_custom is True
    assert "unlimited" in [item[0] for item in mixed_opts]
    enum_opts, enum_custom = schema_choice_options(ArrivalKind)
    assert enum_custom is False
    assert {item[0] for item in enum_opts} == {"deterministic", "poisson", "gamma"}
    assert schema_choice_options(str) is None


def test_dataset_path_rejects_catalog_profile_name() -> None:
    state = WizardState(dataset_plugin="openqa-dataset")
    step = WizardStep(
        id="dataset.path",
        contract="dataset",
        title="path",
        prompt="Dataset path",
        kind="field",
        yaml_path="activations[corpus].config.path",
        default="data/requests.jsonl",
    )
    error = validate_wizard_value(state, step, "openqa")
    assert error is not None
    assert "openqa-dataset" in error
    assert validate_wizard_value(state, step, "data/openqa.jsonl") is None
    assert validate_wizard_value(state, step, "hf://org/openqa") is None


def test_workload_field_steps_distinguish_concurrency_from_sample_count() -> None:
    state = WizardState(workload_plugin="fixed-concurrency")
    steps = {step.id: step for step in wizard_steps(state)}
    load = steps["workload"]
    assert "how load is applied" in load.prompt.casefold()
    concurrency = steps["workload.concurrency"]
    assert "in-flight" in concurrency.prompt.casefold()
    assert concurrency.meaning is not None
    assert "measured_candidates_count" in concurrency.meaning
    samples = steps["workload.measured_candidates_count"]
    assert "sample" in samples.prompt.casefold()
    assert samples.meaning is not None
    assert "not concurrency" in samples.meaning.casefold()


def test_render_wizard_ask_fills_field_with_default() -> None:
    step = WizardStep(
        id="dataset.path",
        contract="dataset",
        title="path",
        prompt="Dataset path",
        kind="field",
        yaml_path="activations[corpus].config.path",
        default=DEFAULT_DATASET_PATH,
    )
    panel = render_wizard_ask(step, index=1, total=8, filled=DEFAULT_DATASET_PATH)
    text = str(panel.renderable)
    assert DEFAULT_DATASET_PATH in text
    assert "type to replace" in text
    assert "default:" not in text


@pytest.mark.asyncio
async def test_dataset_picker_filters_when_typing() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        all_ids = list(app.wizard_picker_ids())
        assert "openai-messages-dataset" in all_ids
        assert "gsm8k-dataset" in all_ids
        assert "alpaca-dataset" in all_ids
        assert getattr(app.focused, "id", None) == "composer"
        await pilot.press(*"gsm8k")
        await pilot.pause(0.05)
        assert list(app.wizard_picker_ids()) == ["gsm8k-dataset"]
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert "gsm8k-dataset" in app.transcript_plain()
        assert app.phase == Phase.CONFIG
        assert app.query_one("#picker").display is False


@pytest.mark.asyncio
async def test_dataset_picker_selects_profile_and_rejects_profile_as_path() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert "openqa-dataset" in app.wizard_picker_ids()
        await pilot.press(*"openqa")
        await pilot.pause(0.05)
        assert list(app.wizard_picker_ids()) == ["openqa-dataset"]
        prompt = str(app.query_one("#picker").get_option_at_index(0).prompt)
        assert prompt.startswith("[1]")
        assert "openqa" in prompt
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app._wizard.dataset_plugin == "openqa-dataset"
        assert app._current_step().id == "dataset.path"
        app.query_one("#composer").value = "openqa"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        assert app._current_step().id == "dataset.path"
        assert "openqa-dataset" in app.transcript_plain()
        composer = app.query_one("#composer", ComposerInput)
        assert composer.value == "openqa"


@pytest.mark.asyncio
async def test_dataset_picker_unknown_query_stays_on_step() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        await pilot.press(*"zzzzz")
        await pilot.pause(0.05)
        assert list(app.wizard_picker_ids()) == []
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        assert "no matching option" in app.transcript_plain()
        composer = app.query_one("#composer", ComposerInput)
        assert composer.value == "zzzzz"


async def _enter_dataset_path_field(pilot, app: BenchTui) -> ComposerInput:
    await pilot.press("enter")
    await pilot.pause(0.05)
    await pilot.press("1")
    await pilot.pause(0.05)
    assert app.phase == Phase.CONFIG
    assert app.query_one("#picker").display is False
    return app.query_one("#composer", ComposerInput)


@pytest.mark.asyncio
async def test_field_step_shows_default_outside_composer() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        composer = await _enter_dataset_path_field(pilot, app)
        assert composer.value == ""
        assert DEFAULT_DATASET_PATH in composer.placeholder
        await pilot.press(*"mine.jsonl")
        await pilot.pause(0.05)
        assert composer.value == "mine.jsonl"
        await pilot.press("enter")
        await pilot.pause(0.05)
        text = app.transcript_plain()
        assert "mine.jsonl" in text
        assert f"mine.jsonl{DEFAULT_DATASET_PATH}" not in text
        assert f"{DEFAULT_DATASET_PATH}mine.jsonl" not in text


def test_looks_like_source_locator_distinguishes_path_from_profile() -> None:
    assert looks_like_source_locator("/Users/zcw/Downloads/open_qa.jsonl")
    assert looks_like_source_locator("data/requests.jsonl")
    assert looks_like_source_locator("hf://org/openqa")
    assert not looks_like_source_locator("openqa")
    assert not looks_like_source_locator("openqa-dataset")
    assert not looks_like_source_locator("/back")
    assert not looks_like_source_locator("/help")
    assert not looks_like_source_locator("/")


@pytest.mark.asyncio
async def test_unix_path_on_dataset_pick_keeps_profile_options() -> None:
    app = BenchTui()
    path = "/Users/zcw/Downloads/sangfor/性能测试工具/open_qa.jsonl"
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app._current_step().id == "dataset"
        assert "openqa-dataset" in app.wizard_picker_ids()
        app.query_one("#composer").value = path
        await pilot.pause(0.05)
        assert app._current_step().id == "dataset"
        assert "openqa-dataset" in app.wizard_picker_ids()
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app._current_step().id == "dataset"
        assert app._wizard.dataset_config["path"] == path
        assert "openqa-dataset" in app.wizard_picker_ids()
        assert "pick a Dataset Profile" in app.transcript_plain()
        await pilot.press(*"openqa")
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app._wizard.dataset_plugin == "openqa-dataset"
        assert app._current_step().id == "dataset.path"
        assert app._wizard.dataset_config["path"] == path


@pytest.mark.asyncio
async def test_empty_enter_after_path_does_not_auto_pick_recommended_profile() -> None:
    app = BenchTui()
    path = "/Users/zcw/Downloads/sangfor/性能测试工具/open_qa.jsonl"
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        app.query_one("#composer").value = path
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app._current_step().id == "dataset"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app._current_step().id == "dataset"
        assert app._wizard.dataset_plugin == ""
        assert "pick a Dataset Profile" in app.transcript_plain()
        assert "openai-messages-dataset" in app.wizard_picker_ids()


@pytest.mark.asyncio
async def test_dataset_path_field_accepts_unix_absolute_path() -> None:
    app = BenchTui()
    path = "/Users/zcw/Downloads/sangfor/性能测试工具/open_qa.jsonl"
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        composer = await _enter_dataset_path_field(pilot, app)
        composer.value = path
        await pilot.press("enter")
        await pilot.pause(0.05)
        text = app.transcript_plain()
        assert "unknown command" not in text
        assert path in text
        assert app._wizard.dataset_config["path"] == path
        assert app._current_step().id != "dataset.path"


@pytest.mark.asyncio
async def test_typing_unix_absolute_path_keeps_dataset_path_ask() -> None:
    app = BenchTui()
    path = "/Users/zcw/Downloads/sangfor/性能测试工具/open_qa.jsonl"
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        composer = await _enter_dataset_path_field(pilot, app)
        composer.value = path
        await pilot.pause(0.05)
        ask = app.query_one("#ask")
        assert ask.display is True
        assert app._picker_kind != "slash"
        assert composer.value == path


@pytest.mark.asyncio
async def test_dataset_path_field_still_runs_slash_commands() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await _enter_dataset_path_field(pilot, app)
        assert app._current_step().id == "dataset.path"
        app.query_one("#composer").value = "/back"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        assert app._current_step().kind == "pick"
        assert "unknown command" not in app.transcript_plain()


@pytest.mark.asyncio
async def test_field_step_empty_enter_keeps_default() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        composer = await _enter_dataset_path_field(pilot, app)
        assert composer.value == ""
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert DEFAULT_DATASET_PATH in app.transcript_plain()


def _workload_field_step(field: str) -> WizardStep:
    return WizardStep(
        id=f"workload.{field}",
        contract="workload",
        title=field,
        prompt=f"fixed-concurrency {field}",
        kind="field",
        yaml_path=f"activations[load].config.{field}",
        default="8" if field == "concurrency" else "200",
    )


def test_validate_wizard_value_rejects_comma_concurrency() -> None:
    state = WizardState(workload_plugin="fixed-concurrency")
    step = _workload_field_step("concurrency")
    error = validate_wizard_value(state, step, "1,2")
    assert error is not None
    assert "concurrency" in error
    assert "1,2" in error
    assert validate_wizard_value(state, step, "8") is None


def test_validate_wizard_value_rejects_comma_measured_candidates() -> None:
    state = WizardState(workload_plugin="fixed-concurrency")
    step = _workload_field_step("measured_candidates_count")
    error = validate_wizard_value(state, step, "1,2")
    assert error is not None
    assert "measured_candidates_count" in error
    assert validate_wizard_value(state, step, "200") is None
    assert validate_wizard_value(state, step, "x2") is None


def test_first_invalid_wizard_index_points_at_bad_workload_field() -> None:
    state = WizardState(
        dataset_plugin="openai-messages-dataset",
        dataset_config={"path": "data/requests.jsonl"},
        workload_plugin="fixed-concurrency",
        workload_config={"concurrency": "1,2"},
    )
    index = first_invalid_wizard_index(state)
    assert index is not None
    assert wizard_steps(state)[index].id == "workload.concurrency"


@pytest.mark.asyncio
async def test_invalid_concurrency_stays_on_field_step() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await _reach_wizard_step(pilot, app, "workload.concurrency")
        app.query_one("#composer").value = "1,2"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        assert app._current_step().id == "workload.concurrency"
        text = app.transcript_plain()
        assert "concurrency" in text
        assert "1,2" in text
        composer = app.query_one("#composer", ComposerInput)
        assert composer.value == "1,2"
        composer.value = "8"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app._current_step().id != "workload.concurrency"


def test_protocol_model_step_defaults_empty() -> None:
    state = WizardState(protocol_plugin="openai-chat")
    step = next(item for item in wizard_steps(state) if item.id == "protocol.model")
    assert step.required is False
    assert not step.default
    panel = render_wizard_ask(step, index=0, total=1)
    text = str(panel.renderable)
    assert "Enter keeps empty" in text
    assert "your-model" not in text
    assert validate_wizard_value(state, step, "") is None


@pytest.mark.asyncio
async def test_empty_enter_keeps_empty_model() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await _reach_wizard_step(pilot, app, "protocol.model")
        await pilot.press("enter")
        await _finish_guided_wizard(pilot, app)
        assert app.phase == Phase.READY
        yaml_text = app.plan_text()
        assert "your-model" not in yaml_text
        protocol = next(
            item
            for item in yaml.safe_load(yaml_text)["activations"]
            if item["plugin"] == "openai-chat"
        )
        assert protocol["config"].get("model", "") == ""


def test_parse_delivery_choice_splits_and_drops_none() -> None:
    assert parse_delivery_choice("") == []
    assert parse_delivery_choice("none") == []
    assert parse_delivery_choice("keep") == ["keep"]
    assert parse_delivery_choice("html-exporter,csv-exporter") == [
        "html-exporter",
        "csv-exporter",
    ]
    assert parse_delivery_choice("keep,html-exporter") == ["html-exporter"]


def test_apply_wizard_value_records_multiple_deliveries() -> None:
    state = WizardState()
    step = WizardStep(
        id="delivery",
        contract="delivery",
        title="Optional Delivery Plugins",
        prompt="",
        kind="pick",
        yaml_path="activations[]",
        options=(
            ("html-exporter", "exporter"),
            ("csv-exporter", "exporter"),
        ),
        multi=True,
    )
    apply_wizard_value(state, step, "html-exporter,csv-exporter")
    assert state.delivery_plugins == ["html-exporter", "csv-exporter"]
    apply_wizard_value(state, step, "none")
    assert state.delivery_plugins == []


@pytest.mark.asyncio
async def test_delivery_picker_space_toggles_enter_submits() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await _reach_wizard_step(pilot, app, "delivery")
        ids = list(app.wizard_picker_ids())
        assert "console-reporter" in ids
        assert "csv-exporter" in ids
        assert "none" not in ids
        assert app.wizard_checked_ids() == ()
        await pilot.press("space")
        await pilot.pause(0.05)
        first = ids[0]
        assert app.wizard_checked_ids() == (first,)
        await pilot.press("down")
        await pilot.press("space")
        await pilot.pause(0.05)
        second = ids[1]
        assert set(app.wizard_checked_ids()) == {first, second}
        await pilot.press("enter")
        await pilot.pause(0.05)
        text = app.transcript_plain()
        assert first in text
        assert second in text
        await _finish_guided_wizard(pilot, app)
        yaml_text = app.plan_text()
        assert f"plugin: {first}" in yaml_text
        assert f"plugin: {second}" in yaml_text
        compiled = compile_mapping(yaml.safe_load(yaml_text))
        identities = {item["plugin"] for item in compiled.plugin_set}
        assert {first, second} <= identities


@pytest.mark.asyncio
async def test_back_to_pick_step_still_moves_highlight() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.05)
        picker = app.query_one("#picker")
        assert getattr(app.focused, "id", None) == "composer"
        before = picker.highlighted
        await pilot.press("down")
        await pilot.pause(0.05)
        assert picker.highlighted != before
        await pilot.press("1")
        await pilot.pause(0.05)
        assert app._current_step().kind == "field"
        await pilot.press(*"/back")
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        assert app._current_step().kind == "pick"
        picker = app.query_one("#picker")
        debug = {
            "focused": getattr(app.focused, "id", None),
            "kind": app._picker_kind,
            "display": picker.display,
            "count": picker.option_count,
            "highlighted": picker.highlighted,
            "composer": app.query_one("#composer").value,
        }
        assert debug["kind"] == "wizard", debug
        assert debug["display"] is True, debug
        assert debug["count"] > 1, debug
        assert debug["focused"] == "composer", debug
        before = picker.highlighted
        await pilot.press("down")
        await pilot.pause(0.05)
        assert picker.highlighted != before, {**debug, "after": picker.highlighted}
        await _finish_guided_wizard(pilot, app)
        app.query_one("#composer").value = "/back"
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.phase == Phase.CONFIG
        picker = app.query_one("#picker")
        assert picker.display is True
        assert app._picker_kind == "wizard"
        before = picker.highlighted
        await pilot.press("down")
        await pilot.pause(0.05)
        assert picker.highlighted != before
        assert getattr(app.focused, "id", None) == "composer"
