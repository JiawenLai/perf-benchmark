"""TUI Host session: YAML in, Headless Run Service out. No mock Trial ticks."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from io import StringIO
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from perf_benchmark.application.run.run_service import HeadlessRunRequest, HeadlessRunService
from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.models import EffectiveConfig
from perf_benchmark.tui.chrome import (
    ComposerInput,
    ConfigStatus,
    FrozenUnofficialDisplay,
    LaunchOptions,
    LiveStrip,
    Phase,
    SlashCommandSuggester,
    glyph,
    startup_logo,
    status_bits,
    terminal_unicode_ok,
)
from perf_benchmark.tui.completion import (
    SLASH_ARG_COMMANDS,
    composer_slash_command,
    direct_cli_completion_flags,
    slash_skills_matching,
)
from perf_benchmark.tui.definition import (
    dump_definition_yaml,
    lifecycle_cues,
    load_tui_definition,
    parse_composer_perf_benchmark,
    write_observation_exposition,
)
from perf_benchmark.tui.errors import format_tui_error
from perf_benchmark.tui.exposition import (
    ensure_bound_exposition,
    render_bind_guide,
    suggested_bind,
)
from perf_benchmark.tui.summary import PROJECTION_REQUIRED, render_summary
from perf_benchmark.tui.sweep import render_frozen_unofficial, render_sweep_compare
from perf_benchmark.plugins.delivery.console_reporter.render import suppress_stdout_report
from perf_benchmark.tui.wizard import (
    WizardState,
    WizardStep,
    apply_wizard_value,
    compile_wizard_definition,
    definition_mapping,
    first_invalid_wizard_index,
    hydrate_wizard,
    looks_like_source_locator,
    options_matching,
    pick_option_label,
    pick_option_text,
    render_wizard_ask,
    render_wizard_fact,
    resolve_save_path,
    validate_wizard_value,
    wizard_current_value,
    wizard_steps,
)

HELP_TEXT = (
    "type / for built-in commands · /run starts Headless Run Service · Ctrl+R same · "
    "/abort cancels · /edit reconfigures · /back one step · /save FILE writes YAML · "
    "/new resets · empty Enter at boot starts guided config · "
    "q / Ctrl+C / Ctrl+Q quit · INFO logs stay in the log file"
)


class BenchTui(App):
    """Chat-style TUI Host. Layout matches the interaction prototype; Trial is real."""

    CSS_PATH = "app.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("q", "quit", "Quit", show=False),
        Binding("ctrl+c", "quit", "Quit", show=False),
        Binding("ctrl+q", "quit", "Quit", show=False),
        Binding("ctrl+r", "start_run", "Run", show=False),
        Binding("escape", "wizard_back", "Back", show=False),
        Binding("up", "picker_up", "Up", show=False),
        Binding("down", "picker_down", "Down", show=False),
        Binding("pageup", "scroll_up", "Hist↑", show=False),
        Binding("pagedown", "scroll_down", "Hist↓", show=False),
    ]

    def __init__(
        self,
        launch: LaunchOptions | None = None,
        *,
        run_service: HeadlessRunService | None = None,
        runner: Callable[..., Any] | None = None,
        exposition_hook: Callable[[EffectiveConfig], EffectiveConfig | None] | None = None,
        bind_hook: Callable[[str, int], None] | None = None,
    ) -> None:
        super().__init__()
        self.launch = launch or LaunchOptions()
        self.phase = Phase.BOOT
        if run_service is not None:
            self._run_service = run_service
        elif runner is not None:
            self._run_service = HeadlessRunService(runner=runner)
        else:
            self._run_service = HeadlessRunService()
        self._exposition_hook = exposition_hook
        self._bind_hook = bind_hook
        self._effective: EffectiveConfig | None = None
        self._document: dict[str, Any] = {}
        self._plan = ""
        self._transcript: list[str] = []
        self._run_task: asyncio.Task[None] | None = None
        self._bind_guide: asyncio.Future[str] | None = None
        self._live_timer = None
        self._ready_announced = False
        self._guided = False
        self._wizard = WizardState()
        self._wizard_i = 0
        self._picker_ids: list[str] = []
        self._picker_kind = ""
        self._slash_moved = False
        self._multi_selected: list[str] = []
        self._multi_step_id = ""
        self._ignore_composer_change = False

    def plan_text(self) -> str:
        return self._plan

    def transcript_plain(self) -> str:
        return "\n".join(self._transcript)

    def wizard_picker_ids(self) -> tuple[str, ...]:
        return tuple(self._picker_ids)

    def wizard_checked_ids(self) -> tuple[str, ...]:
        return tuple(self._multi_selected)

    def _direct_cli_completion_flags(self) -> tuple[str, ...]:
        return direct_cli_completion_flags(self._effective)

    def compose(self) -> ComposeResult:
        yield RichLog(
            id="transcript",
            highlight=True,
            markup=True,
            wrap=True,
            auto_scroll=True,
            max_lines=4000,
        )
        yield LiveStrip(id="live")
        yield Static(id="ask")
        yield OptionList(id="picker", compact=True)
        with Vertical(id="dock"):
            with Horizontal(id="composer-box"):
                yield Static(glyph("caret"), id="caret")
                yield ComposerInput(
                    placeholder="type / for commands · --config case.yaml",
                )
            yield Static(id="statusline")

    def on_mount(self) -> None:
        self.query_one("#transcript", RichLog).can_focus = False
        self.query_one("#live", LiveStrip).can_focus = False
        self.query_one("#ask", Static).can_focus = False
        self.query_one("#caret", Static).can_focus = False
        self.query_one("#statusline", Static).can_focus = False
        self.query_one("#picker", OptionList).display = False
        self.query_one("#ask", Static).display = False
        self.query_one("#live", LiveStrip).hide()
        composer = self.query_one("#composer", ComposerInput)
        composer.flag_source = self._direct_cli_completion_flags
        suggester = composer.suggester
        if isinstance(suggester, SlashCommandSuggester):
            suggester.flag_source = self._direct_cli_completion_flags
        if terminal_unicode_ok():
            self.query_one("#composer-box").add_class("rounded")
        self._write_logo()
        self._say("bench", "Tab completes /commands · errors stay in TUI", dim=True)
        if self.launch.has_definition_input():
            if self.launch.config:
                self._say("bench", f"CLI tui --config {self.launch.config}")
            self._apply_launch(self.launch)
        else:
            self._boot_prompt()
            self._show_boot()
        self.call_after_refresh(self._focus_composer)

    def _focus_composer(self) -> None:
        self.set_focus(self.query_one("#composer", ComposerInput))

    def _refresh_status(self) -> None:
        config = None
        if self.phase == Phase.CONFIG:
            steps = wizard_steps(self._wizard)
            if steps:
                step = steps[min(self._wizard_i, len(steps) - 1)]
                config = ConfigStatus(
                    index=self._wizard_i,
                    total=len(steps),
                    contract=step.contract,
                    title=step.title,
                    yaml_path=step.yaml_path,
                    kind=step.kind,
                    multi=step.multi,
                )
        self.query_one("#statusline", Static).update(status_bits(self.phase, config))

    def _sync_composer(self, *, placeholder: str = "", value: str = "", focus: bool = True) -> None:
        composer = self.query_one("#composer", Input)
        composer.placeholder = placeholder
        composer.value = value
        self._refresh_status()
        if focus:
            self._focus_composer()

    def _plain(self, renderable: Any) -> str:
        if isinstance(renderable, str):
            return renderable
        buffer = StringIO()
        Console(file=buffer, width=120, force_terminal=False, color_system=None).print(renderable)
        return buffer.getvalue().rstrip()

    def _say(self, who: str, text: str | Text, *, dim: bool = False) -> None:
        if who in {"agent", "sys", "system"}:
            who = "bench"
        if who == "user":
            who = "you"
        label = "you" if who == "you" else "bench"
        prefix_style = "cyan" if label == "you" else "green"
        body = text if isinstance(text, Text) else Text(text, style="dim" if dim else "")
        self._transcript.append(f"{label}: {body.plain if isinstance(body, Text) else text}")
        self.query_one("#transcript", RichLog).write(
            Text.assemble((f"{label}: ", prefix_style), body)
        )

    def _write(self, renderable: Any) -> None:
        self._transcript.append(self._plain(renderable))
        self.query_one("#transcript", RichLog).write(renderable)

    def _write_logo(self) -> None:
        logo = startup_logo()
        width = max((len(line) for line in logo.splitlines()), default=0)
        self._transcript.append(logo)
        self.query_one("#transcript", RichLog).write(
            Text(logo, style="bold cyan", no_wrap=True, overflow="ignore"),
            width=width or None,
            expand=False,
            shrink=False,
        )

    def _hide_ask(self) -> None:
        ask = self.query_one("#ask", Static)
        ask.update("")
        ask.display = False

    def _hide_picker(self) -> None:
        picker = self.query_one("#picker", OptionList)
        picker.clear_options()
        picker.display = False
        self._picker_ids = []
        self._picker_kind = ""
        self._slash_moved = False

    def _boot_prompt(self) -> None:
        body = Text.assemble(
            ("/perf-benchmark --config case.yaml --set KEY=VALUE\n", "bold cyan"),
            ("or empty Enter for Catalog-guided config", "bold yellow"),
        )
        self._say("bench", body)

    def _show_boot(self) -> None:
        self._hide_picker()
        self._hide_ask()
        self.query_one("#live", LiveStrip).hide()
        self.phase = Phase.BOOT
        self._guided = False
        self._effective = None
        self._sync_composer(placeholder="--config FILE · empty Enter for guided · type /")

    def _show_ready(self) -> None:
        self._hide_picker()
        self._hide_ask()
        self.query_one("#live", LiveStrip).hide()
        self.phase = Phase.READY
        self._write(
            Panel(self._plan or "(no plan)", title="Benchmark Definition", border_style="cyan")
        )
        if not self._ready_announced:
            if self._guided:
                self._say("bench", "Definition ready · /run · /edit · /back · /save · /new")
            else:
                self._say("bench", "Definition ready · /run · /edit · /save · /new")
            self._ready_announced = True
        placeholder = (
            "/run · /edit · /back · /save · /new"
            if self._guided
            else "/run · /edit · /save · /new · /help"
        )
        self._sync_composer(placeholder=placeholder)

    def _report_error(self, message: str) -> None:
        body = Text.assemble(
            (message, "bold red"),
            "\n",
            (glyph("arrow"), "yellow"),
            ("errors stay in TUI · /edit · /back · /new or retry --config", ""),
        )
        self._write(
            Panel(
                body,
                title="error · TUI stays open",
                subtitle="/edit · /back · /new · /help · /run · /abort",
                border_style="red",
                padding=(0, 1),
            )
        )

    def _apply_launch(self, opts: LaunchOptions) -> bool:
        if not opts.config and not opts.direct_tokens:
            self._report_error("tui needs --config FILE or Direct CLI contract paths")
            self._show_boot()
            return False
        try:
            loaded = load_tui_definition(
                opts.config,
                opts.sets,
                opts.direct_tokens,
            )
        except Exception as exc:
            self._report_error(str(exc))
            self.phase = Phase.BOOT
            self._effective = None
            self._document = {}
            self._plan = ""
            self._sync_composer(placeholder="/new · retry --config · /help")
            return False
        self.launch = opts
        self._effective = loaded.config
        self._document = loaded.document
        self._plan = loaded.plan_text
        self._wizard = hydrate_wizard(loaded.config)
        self._guided = False
        self._ready_announced = False
        self._show_ready()
        return True

    def action_start_run(self) -> None:
        if self.phase in {Phase.READY, Phase.SUMMARY}:
            self._start_run()
        else:
            self._report_error("/run needs a valid Benchmark Definition (--config or Direct CLI)")

    def action_scroll_up(self) -> None:
        self.query_one("#transcript", RichLog).scroll_page_up(animate=False)

    def action_scroll_down(self) -> None:
        self.query_one("#transcript", RichLog).scroll_page_down(animate=False)

    def action_picker_up(self) -> None:
        self.nudge_slash_highlight(-1)

    def action_picker_down(self) -> None:
        self.nudge_slash_highlight(1)

    def action_wizard_back(self) -> None:
        if self._picker_kind == "slash":
            self._hide_picker()
            composer = self.query_one("#composer", Input)
            if composer.value.startswith("/"):
                composer.value = ""
            if self.phase == Phase.CONFIG:
                self._enter_wizard_step()
            else:
                self._focus_composer()
            return
        self._wizard_back()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "composer":
            return
        if self._ignore_composer_change:
            return
        if self._bind_guide is not None and not self._bind_guide.done():
            return
        raw = event.value
        if raw.startswith("/") and " " not in raw and slash_skills_matching(raw):
            self._show_slash_picker(raw)
            return
        if self._picker_kind == "slash":
            self._hide_picker()
            if self.phase == Phase.CONFIG:
                step = self._current_step()
                if step.kind == "pick":
                    query = "" if looks_like_source_locator(raw) else raw
                    self._enter_wizard_step(query=query)
                else:
                    self._enter_wizard_step()
            return
        if self.phase == Phase.CONFIG and self._picker_kind == "wizard":
            self._filter_pick_options(raw)

    def _show_slash_picker(self, value: str) -> None:
        matches = slash_skills_matching(value)
        if not matches:
            self._restore_after_non_command_slash(value)
            return
        picker = self.query_one("#picker", OptionList)
        picker.clear_options()
        self._picker_ids = [cmd for cmd, _meaning in matches]
        self._picker_kind = "slash"
        self._slash_moved = False
        if self.phase == Phase.CONFIG:
            self._hide_ask()
        for i, (cmd, meaning) in enumerate(matches):
            picker.add_option(Option(f"[{i + 1}] {cmd}  —  {meaning}"))
        picker.highlighted = 0
        picker.display = True

    def _restore_after_non_command_slash(self, value: str) -> None:
        """Keep composer text; `/Users/...` is a path, not an unknown command prefix."""

        picker = self.query_one("#picker", OptionList)
        picker.clear_options()
        picker.display = False
        self._picker_ids = []
        self._slash_moved = False
        if self.phase != Phase.CONFIG:
            self._picker_kind = ""
            return
        step = self._current_step()
        steps = wizard_steps(self._wizard)
        current = wizard_current_value(self._wizard, step.id) or step.default or ""
        self._show_ask(
            step,
            index=self._wizard_i,
            total=len(steps),
            filled=(current or None) if step.kind == "field" else None,
        )
        if step.kind == "pick":
            query = "" if looks_like_source_locator(value) else value
            self._render_pick_options(step, query)
            return
        self._picker_kind = ""

    def nudge_slash_highlight(self, delta: int) -> bool:
        if self._picker_kind not in {"slash", "wizard"}:
            return False
        picker = self.query_one("#picker", OptionList)
        if not picker.display or picker.option_count == 0:
            return False
        if picker.highlighted is None:
            picker.highlighted = 0 if delta > 0 else picker.option_count - 1
        elif delta > 0:
            picker.action_cursor_down()
        else:
            picker.action_cursor_up()
        if self._picker_kind == "slash":
            self._slash_moved = True
        return True

    def pick_slash_index(self, idx: int) -> bool:
        if not (0 <= idx < len(self._picker_ids)):
            return False
        if self._picker_kind == "slash":
            self._apply_slash_pick(self._picker_ids[idx])
            return True
        if self._picker_kind == "wizard":
            option_id = self._picker_ids[idx]
            if self._current_step().multi:
                self._toggle_multi_id(option_id)
                return True
            self._apply_wizard_value(option_id)
            return True
        return False

    def toggle_picker_option(self) -> bool:
        if self._picker_kind != "wizard" or self.phase != Phase.CONFIG:
            return False
        step = self._current_step()
        if not step.multi:
            return False
        highlighted = self._highlighted_picker_id()
        if not highlighted:
            return False
        self._toggle_multi_id(highlighted)
        return True

    def _apply_slash_pick(self, cmd: str) -> None:
        if cmd in SLASH_ARG_COMMANDS:
            self._hide_picker()
            self._sync_composer(value=f"{cmd} ", focus=True)
            return
        self._hide_picker()
        self._say("you", cmd)
        self._dispatch_slash(cmd)
        self._restore_wizard_picker_if_needed()
        self.call_after_refresh(self._focus_composer)

    def _resolve_slash_submit(self, raw: str) -> str | None:
        if not raw.startswith("/") or " " in raw:
            return raw
        if raw.casefold().startswith("/perf-benchmark"):
            return raw
        matches = slash_skills_matching(raw)
        exact = next((cmd for cmd, _meaning in matches if cmd.casefold() == raw.casefold()), None)
        if exact is not None:
            return exact
        if len(matches) == 1:
            return matches[0][0]
        if raw == "/" and self._slash_moved and self._picker_ids:
            picker = self.query_one("#picker", OptionList)
            idx = picker.highlighted if picker.highlighted is not None else 0
            if 0 <= idx < len(self._picker_ids):
                cmd = self._picker_ids[idx]
                if cmd in SLASH_ARG_COMMANDS:
                    self._apply_slash_pick(cmd)
                    return None
                return cmd
        if matches or raw == "/":
            self._say("bench", "pick a command · ↓ / 1 2 3")
            return None
        return raw

    def on_input_submitted(self, event: Input.Submitted) -> None:
        raw = event.value.strip()
        if raw.startswith("/"):
            resolved = self._resolve_slash_submit(raw)
            if resolved is None:
                self._focus_composer()
                return
            raw = resolved
        self._ignore_composer_change = True
        try:
            event.input.value = ""
        finally:
            self._ignore_composer_change = False
        if not raw:
            self._say("you", "(empty)")
            if self._bind_guide is not None and not self._bind_guide.done():
                self._say("bench", "enter host:port for Observation Exposition")
                self._focus_composer()
            elif self.phase == Phase.BOOT:
                self._start_guided()
            elif self.phase == Phase.CONFIG:
                self._apply_wizard_input("")
            elif self.phase in {Phase.READY, Phase.SUMMARY}:
                self._say("bench", "type /run to start")
                self._focus_composer()
            else:
                self._say("bench", "pass --config FILE, /perf-benchmark …, or /help")
                self._focus_composer()
            return
        self._say("you", raw)
        command = composer_slash_command(raw)
        if command is not None:
            if command == "/perf-benchmark":
                try:
                    self._apply_launch(parse_composer_perf_benchmark(raw))
                except Exception as exc:
                    self._report_error(str(exc))
                self._focus_composer()
                return
            if not self._dispatch_slash(raw):
                self._say("bench", f"unknown command {raw} · try /help")
            self._restore_wizard_picker_if_needed()
            self.call_after_refresh(self._focus_composer)
            return
        if raw.startswith("/") and not self._slash_can_be_value():
            self._say("bench", f"unknown command {raw} · try /help")
            self._restore_wizard_picker_if_needed()
            self.call_after_refresh(self._focus_composer)
            return
        if self._complete_bind_guide(raw):
            return
        if self.phase == Phase.BOOT:
            self._apply_launch(LaunchOptions(config=raw, sets=self.launch.sets))
            return
        if self.phase == Phase.CONFIG:
            self._apply_wizard_input(raw)
            return
        self._say("bench", "commands: /run · /edit · /back · /save · /new · /help")
        self._focus_composer()

    def _slash_can_be_value(self) -> bool:
        if self._bind_guide is not None and not self._bind_guide.done():
            return True
        return self.phase in {Phase.BOOT, Phase.CONFIG}

    def _dispatch_slash(self, raw: str) -> bool:
        low = raw.strip().casefold()
        if low == "/run":
            self.action_start_run()
            return True
        if low == "/abort":
            if self.phase in {Phase.PREPARING, Phase.RUNNING}:
                self._abort_run()
            else:
                self._say("bench", "/abort only while preparing or running")
            return True
        if low == "/new":
            self._new_round()
            return True
        if low == "/edit":
            self._edit_config()
            return True
        if low == "/back":
            self._wizard_back()
            return True
        if low == "/save" or low.startswith("/save "):
            self._save_definition(raw)
            return True
        if low == "/help":
            self._say("bench", HELP_TEXT)
            return True
        return False

    def _new_round(self) -> None:
        self._stop_live_poll()
        self._cancel_run_task()
        self._effective = None
        self._document = {}
        self._plan = ""
        self._ready_announced = False
        self._guided = False
        self._wizard = WizardState()
        self._wizard_i = 0
        self.query_one("#live", LiveStrip).hide()
        self._hide_picker()
        self._say("bench", "── new round ── scroll up for history")
        self._boot_prompt()
        self._show_boot()

    def _start_guided(self) -> None:
        self._hide_picker()
        self.query_one("#live", LiveStrip).hide()
        self.phase = Phase.CONFIG
        self._wizard_i = 0
        self._guided = True
        self._wizard = WizardState()
        self._effective = None
        self._document = {}
        self._plan = ""
        self._ready_announced = False
        self._say("bench", "guided config · Catalog Plugins · /back · Esc")
        self._enter_wizard_step()

    def _edit_config(self) -> None:
        if self.phase in {Phase.PREPARING, Phase.RUNNING}:
            self._report_error("preparing/running · /abort first · then /edit")
            self._focus_composer()
            return
        if self._effective is not None:
            self._wizard = hydrate_wizard(self._effective)
        self._hide_picker()
        self.query_one("#live", LiveStrip).hide()
        self.phase = Phase.CONFIG
        self._wizard_i = 0
        self._guided = True
        self._ready_announced = False
        self._say("bench", "edit config · current values kept as defaults · /back · /new")
        self._enter_wizard_step()

    def _wizard_back(self) -> None:
        if self.phase in {Phase.PREPARING, Phase.RUNNING}:
            self._say("bench", "preparing/running · /abort first")
            self._focus_composer()
            return
        if self.phase == Phase.SUMMARY:
            self._say("bench", "summary · /edit · /run · /new")
            self._focus_composer()
            return
        if self.phase == Phase.BOOT:
            self._say("bench", "boot · empty Enter for guided · or --config")
            self._focus_composer()
            return
        if self.phase == Phase.READY:
            if not self._guided:
                self._say(
                    "bench", "opened from YAML · /edit keeps values and re-enters guided config"
                )
                self._focus_composer()
                return
            steps = wizard_steps(self._wizard)
            self.phase = Phase.CONFIG
            self._wizard_i = max(0, len(steps) - 1)
            self._ready_announced = False
            self._say("bench", "back · last guided step")
            self._enter_wizard_step()
            return
        if self.phase != Phase.CONFIG:
            self._focus_composer()
            return
        if self._wizard_i <= 0:
            self._say("bench", "already at the first step · /edit restart · /new abandon")
            self._enter_wizard_step()
            return
        self._wizard_i -= 1
        steps = wizard_steps(self._wizard)
        if self._wizard_i >= len(steps):
            self._wizard_i = max(0, len(steps) - 1)
        step = steps[self._wizard_i]
        self._say("bench", f"back · {step.title}")
        self._enter_wizard_step()

    def _restore_wizard_picker_if_needed(self) -> None:
        if self.phase != Phase.CONFIG:
            return
        picker = self.query_one("#picker", OptionList)
        if picker.display or self._picker_kind:
            return
        self._enter_wizard_step()

    def _current_step(self):
        steps = wizard_steps(self._wizard)
        return steps[min(self._wizard_i, len(steps) - 1)]

    def _enter_wizard_step(self, query: str = "") -> None:
        steps = wizard_steps(self._wizard)
        if self._wizard_i >= len(steps):
            self._finish_guided()
            return
        step = steps[self._wizard_i]
        if step.kind == "pick":
            self._show_pick_step(step, index=self._wizard_i, total=len(steps), query=query)
        else:
            self._show_field_step(step, index=self._wizard_i, total=len(steps))

    def _show_ask(self, step, *, index: int, total: int, filled: str | None = None) -> None:
        ask = self.query_one("#ask", Static)
        ask.display = True
        ask.update(render_wizard_ask(step, index=index, total=total, filled=filled))

    def _show_pick_step(self, step, *, index: int, total: int, query: str = "") -> None:
        self._show_ask(step, index=index, total=total)
        self._picker_kind = "wizard"
        if step.multi:
            if self._multi_step_id != step.id:
                self._multi_step_id = step.id
                raw = wizard_current_value(self._wizard, step.id) or step.default or ""
                self._multi_selected = [
                    item for item in raw.split(",") if item and item != "none"
                ]
        else:
            self._multi_step_id = ""
            self._multi_selected = []
        self._render_pick_options(step, query)
        hint = (
            "space toggles · Enter submits · type to search · /back"
            if step.multi
            else "type to search · ↑↓ / 1 2 3 · /back"
        )
        self._sync_composer(
            placeholder=f"{index + 1}/{total} {step.title} · {hint}",
            value=query,
        )

    def _filter_pick_options(self, query: str) -> None:
        if self.phase != Phase.CONFIG:
            return
        step = self._current_step()
        if step.kind != "pick":
            return
        self._render_pick_options(step, "" if looks_like_source_locator(query) else query)

    def _render_pick_options(self, step, query: str) -> None:
        picker = self.query_one("#picker", OptionList)
        keep_id = None
        if picker.option_count and picker.highlighted is not None:
            if 0 <= picker.highlighted < len(self._picker_ids):
                keep_id = self._picker_ids[picker.highlighted]
        matches = options_matching(query, step.options)
        picker.clear_options()
        self._picker_ids = [value for value, _desc in matches]
        self._picker_kind = "wizard"
        current = wizard_current_value(self._wizard, step.id) or step.default
        highlight = 0
        checked = set(self._multi_selected)
        for i, (value, desc) in enumerate(matches):
            if step.multi:
                mark = "[*] " if value in checked else "[ ] "
            else:
                mark = "* " if current and value == current else ""
            picker.add_option(Option(f"[{i + 1}] {mark}{pick_option_text(value, desc)}", id=value))
            if keep_id and value == keep_id:
                highlight = i
            elif not keep_id and step.multi and value in checked:
                highlight = i
            elif not keep_id and not step.multi and current and value == current:
                highlight = i
        if picker.option_count:
            picker.highlighted = highlight
        picker.display = True
        if picker.option_count and picker.highlighted is None:
            picker.highlighted = highlight

    def _highlighted_picker_id(self) -> str | None:
        picker = self.query_one("#picker", OptionList)
        if not picker.display or picker.option_count == 0:
            return None
        idx = picker.highlighted if picker.highlighted is not None else 0
        if 0 <= idx < len(self._picker_ids):
            return self._picker_ids[idx]
        return None

    def _toggle_multi_id(self, option_id: str) -> None:
        selected = [item for item in self._multi_selected]
        if option_id == "keep":
            self._multi_selected = [] if "keep" in selected else ["keep"]
        elif option_id == "none":
            self._multi_selected = []
        else:
            selected = [item for item in selected if item not in {"keep", "none"}]
            if option_id in selected:
                selected.remove(option_id)
            else:
                selected.append(option_id)
            self._multi_selected = selected
        step = self._current_step()
        query = self.query_one("#composer", Input).value
        if query.startswith("/"):
            query = ""
        self._render_pick_options(step, query)
        self._focus_composer()

    def _show_field_step(self, step, *, index: int, total: int) -> None:
        self._hide_picker()
        current = wizard_current_value(self._wizard, step.id) or step.default or ""
        self._show_ask(step, index=index, total=total, filled=current or None)
        self._sync_composer(
            placeholder=current or f"{index + 1}/{total} {step.yaml_path} · /back",
            value="",
        )

    def _apply_wizard_input(self, raw: str) -> None:
        step = self._current_step()
        if step.kind == "pick" and looks_like_source_locator(raw):
            if step.id == "dataset":
                self._keep_dataset_path_for_profile_pick(raw.strip())
                return
            self._say("bench", "not a Plugin option · type to search or use ↑↓")
            composer = self.query_one("#composer", Input)
            if composer.value != raw:
                composer.value = raw
            self._focus_composer()
            return
        if (
            step.kind == "pick"
            and step.id == "dataset"
            and not raw.strip()
            and looks_like_source_locator(str(self._wizard.dataset_config.get("path") or ""))
        ):
            self._say("bench", "pick a Dataset Profile · type to search or 1 2 3")
            self._enter_wizard_step()
            return
        if step.kind == "pick" and step.multi:
            chosen = list(self._multi_selected)
            self._apply_wizard_value(",".join(chosen) if chosen else "none")
            return
        if step.kind == "pick":
            value = self._resolve_pick_input(step, raw)
            if value is None:
                composer = self.query_one("#composer", Input)
                if composer.value != raw:
                    composer.value = raw
                self._focus_composer()
                return
        else:
            value = (
                raw
                or wizard_current_value(self._wizard, step.id)
                or step.default
                or ""
            )
        self._apply_wizard_value(value)

    def _keep_dataset_path_for_profile_pick(self, path: str) -> None:
        """Accept a source locator without consuming the Dataset Profile pick."""

        self._wizard.dataset_config["path"] = path
        self._write(
            render_wizard_fact(
                WizardStep(
                    id="dataset.path",
                    contract="dataset",
                    title="path",
                    prompt="Dataset path",
                    kind="field",
                    yaml_path="activations[corpus].config.path",
                ),
                path,
            )
        )
        self._say("bench", "pick a Dataset Profile")
        self._enter_wizard_step()

    def _resolve_pick_input(self, step, raw: str) -> str | None:
        visible = self._picker_ids or [opt for opt, _desc in step.options]
        text = raw.strip()
        if text.isdigit() and 1 <= int(text) <= len(visible):
            return visible[int(text) - 1]
        matches = options_matching(text, step.options)
        if not text:
            highlighted = self._highlighted_picker_id()
            if highlighted:
                return highlighted
            value = (
                wizard_current_value(self._wizard, step.id)
                or step.default
                or (visible[0] if visible else "")
            )
            if value not in {opt for opt, _ in step.options} and not step.allow_custom:
                return visible[0] if visible else None
            return value
        if len(matches) == 1:
            return matches[0][0]
        folded = text.casefold()
        exact = next((opt for opt, _desc in matches if opt.casefold() == folded), None)
        if exact is None:
            exact = next(
                (
                    opt
                    for opt, _desc in matches
                    if pick_option_label(opt).casefold() == folded
                ),
                None,
            )
        if exact is not None:
            return exact
        highlighted = self._highlighted_picker_id()
        if highlighted and highlighted in {opt for opt, _desc in matches}:
            return highlighted
        if matches:
            return matches[0][0]
        if step.allow_custom:
            return text
        self._say("bench", "no matching option · type to search or use ↑↓")
        return None

    def _apply_wizard_value(self, value: str) -> None:
        step = self._current_step()
        error = validate_wizard_value(self._wizard, step, value)
        if error:
            self._report_error(error)
            composer = self.query_one("#composer", Input)
            self._ignore_composer_change = True
            try:
                composer.value = value
            finally:
                self._ignore_composer_change = False
            self._focus_composer()
            return
        apply_wizard_value(self._wizard, step, value)
        self._multi_selected = []
        self._multi_step_id = ""
        self._hide_picker()
        self._write(render_wizard_fact(step, value))
        self._wizard_i += 1
        self._enter_wizard_step()

    def _finish_guided(self) -> None:
        try:
            self._effective = compile_wizard_definition(self._wizard)
            self._document = definition_mapping(self._wizard)
            self._plan = dump_definition_yaml(self._document)
        except Exception as exc:
            self._report_error(str(exc))
            steps = wizard_steps(self._wizard)
            invalid = first_invalid_wizard_index(self._wizard)
            self._wizard_i = invalid if invalid is not None else max(0, len(steps) - 1)
            self._enter_wizard_step()
            step = self._current_step()
            typed = wizard_current_value(self._wizard, step.id)
            if typed:
                composer = self.query_one("#composer", Input)
                self._ignore_composer_change = True
                try:
                    composer.value = typed
                finally:
                    self._ignore_composer_change = False
            return
        self._guided = True
        self._ready_announced = False
        self._show_ready()

    def _save_definition(self, raw: str) -> None:
        if self._effective is None and not self._document:
            self._report_error(
                "/save needs an in-memory Benchmark Definition (finish guided config or --config)"
            )
            return
        stripped = raw.strip()
        rest = stripped[5:].strip() if stripped.casefold().startswith("/save") else ""
        try:
            path = resolve_save_path(rest or None, opened_config=self.launch.config)
            path.parent.mkdir(parents=True, exist_ok=True)
            body = dump_definition_yaml(self._document) if self._document else self._plan
            path.write_text(body, encoding="utf-8")
        except Exception as exc:
            self._report_error(str(exc))
            return
        self._say("bench", f"wrote Benchmark Definition · {path}")

    def on_key(self, event) -> None:
        if getattr(event, "key", "") == "space" or event.character == " ":
            if self.toggle_picker_option():
                event.stop()
            return
        picker = self.query_one("#picker", OptionList)
        if not picker.display or not event.character or not event.character.isdigit():
            return
        idx = int(event.character) - 1
        if self._picker_kind == "slash":
            if self.pick_slash_index(idx):
                event.stop()
            return
        composer = self.query_one("#composer", Input)
        if composer.value.strip():
            return
        if self.phase == Phase.CONFIG and 0 <= idx < len(self._picker_ids):
            event.stop()
            option_id = self._picker_ids[idx]
            if self._current_step().multi:
                self._toggle_multi_id(option_id)
                return
            self._apply_wizard_value(option_id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if self._picker_kind == "slash":
            if 0 <= event.option_index < len(self._picker_ids):
                self._apply_slash_pick(self._picker_ids[event.option_index])
            return
        if self.phase != Phase.CONFIG:
            return
        step = self._current_step()
        if step.kind != "pick":
            return
        opt_id = getattr(event.option, "id", None) or event.option_id
        if opt_id is None:
            opt_id = self._picker_ids[event.option_index]
        if step.multi:
            self._toggle_multi_id(str(opt_id))
            return
        self._apply_wizard_value(str(opt_id))

    def _start_run(self) -> None:
        if self._effective is None and not self._document:
            self._report_error("/run needs a valid Benchmark Definition (--config or Direct CLI)")
            return
        try:
            if self._guided:
                self._effective = compile_wizard_definition(self._wizard)
                self._document = definition_mapping(self._wizard)
                self._plan = dump_definition_yaml(self._document)
            elif self._document:
                self._effective = compile_mapping(self._document)
        except Exception as exc:
            self._report_error(str(exc))
            if self._guided:
                self.phase = Phase.CONFIG
                steps = wizard_steps(self._wizard)
                idx = next((i for i, s in enumerate(steps) if s.id == "dataset.path"), None)
                if idx is None:
                    idx = first_invalid_wizard_index(self._wizard)
                if idx is not None:
                    self._wizard_i = idx
                    self._enter_wizard_step()
            return
        if self._effective is None:
            self._report_error("/run needs a valid Benchmark Definition (--config or Direct CLI)")
            return
        self._stop_live_poll()
        self._cancel_run_task()
        self._hide_picker()
        self.query_one("#live", LiveStrip).hide()
        self.phase = Phase.PREPARING
        self._say("bench", "Run start · Headless Run Service")
        for title, detail in lifecycle_cues(self._effective):
            self._say("bench", f"{title} · {detail}")
        self._sync_composer(placeholder="preparing…  /abort")
        self._run_task = asyncio.create_task(self._execute_run())

    async def _execute_run(self) -> None:
        try:
            await asyncio.sleep(0)
            if self.phase != Phase.PREPARING or self._effective is None:
                return
            config = await ensure_bound_exposition(
                self._effective,
                binder=self._bind_hook,
                guide=self._guide_exposition_bind,
                commit=self._commit_definition,
                persist_choice=self._persist_exposition_choice,
            )
            if self.phase != Phase.PREPARING:
                return
            if self._exposition_hook is not None:
                hooked = self._exposition_hook(config)
                if hooked is not None:
                    config = hooked
            self.phase = Phase.RUNNING
            self._refresh_status()
            with suppress_stdout_report():
                execute = asyncio.create_task(
                    self._run_service.execute(HeadlessRunRequest(config))
                )
                try:
                    await asyncio.sleep(0)
                    self._start_live_poll(config)
                    result = await execute
                except BaseException:
                    if not execute.done():
                        execute.cancel()
                    raise
            self._stop_live_poll()
            self._show_summary(result)
        except asyncio.CancelledError:
            self._stop_live_poll()
            self._hide_ask()
            if self.phase in {Phase.PREPARING, Phase.RUNNING}:
                self._finish_abort()
            raise
        except Exception as exc:
            self._stop_live_poll()
            self._hide_ask()
            self.query_one("#live", LiveStrip).hide()
            path = str(self._wizard.dataset_config.get("path") or "")
            if not path and self._effective is not None and self._effective.dataset.path:
                path = str(self._effective.dataset.path)
            self._report_error(
                format_tui_error(
                    exc,
                    dataset_plugin=self._wizard.dataset_plugin,
                    dataset_path=path,
                )
            )
            self.phase = Phase.READY
            self._sync_composer(placeholder="/run · /new · /help")

    def _start_live_poll(self, config: EffectiveConfig) -> None:
        self._stop_live_poll()
        live = self.query_one("#live", LiveStrip)
        exposition = config.quality.observation_exposition
        scrape_url = ""
        if exposition is not None:
            scrape_url = f"http://{exposition.host}:{int(exposition.port)}/metrics"
            live.bind_scrape_url(scrape_url)
        live.set_unofficial_freeze_handler(self._archive_unofficial)
        live.show_running()
        live.refresh_live()
        self._live_timer = self.set_interval(0.5, live.refresh_live)
        self._sync_composer(
            placeholder=(
                f"running · scrape {scrape_url} · /abort" if scrape_url else "running · /abort"
            )
        )

    def _stop_live_poll(self) -> None:
        timer = self._live_timer
        self._live_timer = None
        if timer is not None:
            timer.stop()

    def _commit_definition(self, config: EffectiveConfig) -> None:
        self._effective = config

    def _persist_exposition_choice(self, config: EffectiveConfig) -> None:
        exposition = config.quality.observation_exposition
        if exposition is None:
            return
        write_observation_exposition(
            self._document, host=exposition.host, port=int(exposition.port)
        )
        self._plan = dump_definition_yaml(self._document)

    def _complete_bind_guide(self, raw: str) -> bool:
        pending = self._bind_guide
        if pending is None or pending.done():
            return False
        pending.set_result(raw)
        return True

    async def _guide_exposition_bind(self, host: str, port: int, error: str) -> str | None:
        self._bind_guide = asyncio.get_running_loop().create_future()
        self._hide_picker()
        self._say("bench", f"Observation Exposition failed to bind {host}:{port}")
        ask = self.query_one("#ask", Static)
        ask.display = True
        ask.update(render_bind_guide(host=host, port=port, error=error))
        self._sync_composer(
            placeholder="host:port · one retry · /abort",
            value=suggested_bind(host, port),
        )
        try:
            return await self._bind_guide
        finally:
            self._bind_guide = None
            self._hide_ask()

    def _archive_unofficial(self, frozen: FrozenUnofficialDisplay) -> None:
        self._write(render_frozen_unofficial(frozen.display, frozen.snapshot))

    def _show_summary(self, result: object) -> None:
        self._stop_live_poll()
        self._hide_ask()
        live = self.query_one("#live", LiveStrip)
        live.refresh_live()
        live.freeze_remaining()
        live.hide()
        body = render_summary(result, self._effective)
        trials = tuple(getattr(result, "trials", ()) or ())
        if body == PROJECTION_REQUIRED:
            self._say("bench", body)
        else:
            self._write(body)
            if len(trials) > 1:
                self._write(render_sweep_compare(trials))
        self.phase = Phase.SUMMARY
        if body != PROJECTION_REQUIRED and len(trials) > 1:
            self._say(
                "bench",
                "Sweep compare from Projection · PageUp for each point · /run · /new",
            )
        else:
            self._say("bench", "Summary above · PageUp for lifecycle · /run · /new")
        self._sync_composer(placeholder="/run · /new · /help")

    def _abort_run(self) -> None:
        task = self._run_task
        if task is not None and not task.done():
            task.cancel()
            return
        self._finish_abort()

    def _finish_abort(self) -> None:
        if self.phase not in {Phase.PREPARING, Phase.RUNNING}:
            return
        was = self.phase
        self._stop_live_poll()
        self._hide_ask()
        self.query_one("#live", LiveStrip).hide()
        self.phase = Phase.SUMMARY
        self._say("bench", f"aborted during {was.value}")
        self._sync_composer(placeholder="/run · /new · /help")

    def _cancel_run_task(self) -> None:
        task = self._run_task
        self._run_task = None
        if task is not None and not task.done():
            task.cancel()
