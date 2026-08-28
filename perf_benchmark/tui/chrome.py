"""TUI Host chrome: phase names, composer, live strip. Interaction follows the prototype."""

from __future__ import annotations

import os
import sys
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.suggester import Suggester
from textual.widgets import Input, Static

from perf_benchmark.tui.completion import (
    composer_completion_lines,
    direct_cli_completion_flags,
)
from perf_benchmark.tui.live import (
    UNOFFICIAL_CHARTS,
    parse_exposition_text,
    plain,
    render_inflight_chart,
    render_self_observation,
    render_unofficial_chart,
    scrape_exposition,
    unofficial_snapshot,
)


class Phase(str, Enum):
    BOOT = "boot"
    CONFIG = "config"
    READY = "ready"
    PREPARING = "preparing"
    RUNNING = "running"
    SUMMARY = "summary"


@dataclass(frozen=True, slots=True)
class LaunchOptions:
    config: str | None = None
    sets: tuple[str, ...] = ()
    direct_tokens: tuple[str, ...] = ()

    def has_definition_input(self) -> bool:
        return bool(self.config) or bool(self.sets) or bool(self.direct_tokens)


@dataclass(frozen=True, slots=True)
class ConfigStatus:
    index: int
    total: int
    contract: str
    title: str
    yaml_path: str
    kind: str
    multi: bool = False


STARTUP_LOGO = Path(__file__).with_name("logo.txt").read_text(encoding="utf-8").rstrip("\n")
ASCII_STARTUP_LOGO = "perf-benchmark"


def terminal_unicode_ok() -> bool:
    flag = os.environ.get("PERF_TUI_ASCII", "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return False
    encoding = (getattr(sys.stdout, "encoding", None) or "").replace("-", "").lower()
    return encoding in {"utf8", "utf8sig"} or bool(os.environ.get("WT_SESSION"))


def startup_logo() -> str:
    return STARTUP_LOGO if terminal_unicode_ok() else ASCII_STARTUP_LOGO


def glyph(name: str) -> str:
    unicode_ok = terminal_unicode_ok()
    table = {
        "caret": "❯ " if unicode_ok else "> ",
        "ok": "✓" if unicode_ok else "+",
        "fail": "✗" if unicode_ok else "x",
        "arrow": "→ " if unicode_ok else "-> ",
        "ellipsis": "…" if unicode_ok else "...",
    }
    return table[name]


class SlashCommandSuggester(Suggester):
    def __init__(self, flag_source: Callable[[], Sequence[str]] | None = None) -> None:
        super().__init__(use_cache=False, case_sensitive=False)
        self.flag_source = flag_source or (lambda: direct_cli_completion_flags(None))

    async def get_suggestion(self, value: str) -> str | None:
        options = composer_completion_lines(value, self.flag_source())
        if not options:
            return None
        for option in options:
            if option != value and option.casefold().startswith(value.casefold()):
                return option
        return options[0] if options[0] != value else None


class ComposerInput(Input):
    BINDINGS = [
        Binding("tab", "complete", "Complete", show=False, priority=True),
        Binding("shift+tab", "complete_prev", "Previous", show=False, priority=True),
        Binding("down", "slash_move_down", "Next command", show=False),
        Binding("up", "slash_move_up", "Previous command", show=False),
    ]

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("suggester", SlashCommandSuggester())
        kwargs.setdefault("id", "composer")
        super().__init__(**kwargs)
        self.flag_source: Callable[[], Sequence[str]] = direct_cli_completion_flags
        self._cycle: list[str] = []
        self._cycle_i = -1

    def on_key(self, event: events.Key) -> None:
        if event.key == "space" or event.character == " ":
            toggle = getattr(self.app, "toggle_picker_option", None)
            if callable(toggle) and toggle():
                event.prevent_default()
                event.stop()
            return
        if not event.character or not event.character.isdigit():
            return
        picker_kind = getattr(self.app, "_picker_kind", "")
        if picker_kind == "wizard" and self.value:
            return
        pick = getattr(self.app, "pick_slash_index", None)
        if callable(pick) and pick(int(event.character) - 1):
            event.prevent_default()
            event.stop()

    def action_slash_move_down(self) -> None:
        self._nudge_slash(1)

    def action_slash_move_up(self) -> None:
        self._nudge_slash(-1)

    def _nudge_slash(self, delta: int) -> None:
        nudge = getattr(self.app, "nudge_slash_highlight", None)
        if callable(nudge):
            nudge(delta)

    def action_complete(self) -> None:
        self._apply_completion(delta=1)

    def action_complete_prev(self) -> None:
        self._apply_completion(delta=-1)

    def _apply_completion(self, *, delta: int) -> None:
        value = self.value
        options = composer_completion_lines(value, self.flag_source())
        if not options:
            return
        if value in options and options == self._cycle:
            self._cycle_i = (self._cycle_i + delta) % len(self._cycle)
        elif value in options:
            self._cycle = options
            self._cycle_i = (options.index(value) + delta) % len(options)
        else:
            self._cycle = options
            self._cycle_i = 0 if delta >= 0 else len(options) - 1
        self.value = self._cycle[self._cycle_i]
        self.cursor_position = len(self.value)


@dataclass(frozen=True, slots=True)
class FrozenUnofficialDisplay:
    """Last unofficial snapshot plus live-strip text, frozen as display-only history."""

    snapshot: Mapping[str, tuple[float, ...]]
    display: str


class LiveStrip(Vertical):
    """RUNNING strip: Observation Exposition scrape + unofficial AM charts."""

    DEFAULT_CSS = """
    LiveStrip #chart-ttft, LiveStrip #chart-tpot, LiveStrip #chart-decode,
    LiveStrip #chart-inflight { height: 5; }
    LiveStrip #live-samples { height: 9; }
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._scrape_source: Callable[[], str] | None = None
        self._scrape_url: str | None = None
        self._in_flight_ring: deque[float] = deque(maxlen=120)
        self._displayed = ""
        self._last_unofficial: dict[str, tuple[float, ...]] = {}
        self._last_live_display = ""
        self._had_unofficial_points = False
        self._on_unofficial_freeze: Callable[[FrozenUnofficialDisplay], None] | None = None

    def compose(self) -> ComposeResult:
        yield Static("Load Execution in progress · /abort", id="live-progress")
        yield Static(id="chart-ttft")
        yield Static(id="chart-tpot")
        yield Static(id="chart-decode")
        yield Static(id="chart-inflight")
        yield Static(id="live-samples")

    def use_scrape(self, source: Callable[[], str]) -> None:
        self._scrape_source = source

    def bind_scrape_url(self, url: str) -> None:
        self._scrape_url = url

    def set_unofficial_freeze_handler(
        self, handler: Callable[[FrozenUnofficialDisplay], None] | None
    ) -> None:
        self._on_unofficial_freeze = handler

    def displayed_text(self) -> str:
        return self._displayed

    def show_running(self) -> None:
        self.display = True
        self._in_flight_ring.clear()
        self._last_unofficial = {}
        self._last_live_display = ""
        self._had_unofficial_points = False

    def hide(self) -> None:
        self.display = False

    def freeze_remaining(self) -> None:
        """Archive the last Trial when execute() returns with unofficial points still held."""

        if self._had_unofficial_points or self._last_unofficial:
            self._emit_unofficial_freeze()

    def refresh_live(self) -> None:
        scrape = parse_exposition_text(self._read_scrape())
        inflight = scrape.gauges.get("in_flight")
        if inflight is not None:
            self._in_flight_ring.append(float(inflight))
        unofficial = unofficial_snapshot()
        if unofficial:
            self._last_unofficial = {key: tuple(points) for key, points in unofficial.items()}
            self._had_unofficial_points = True
        elif self._had_unofficial_points:
            self._emit_unofficial_freeze()
        charts = [
            render_unofficial_chart(label, unit, unofficial.get(key, ()))
            for key, label, unit in UNOFFICIAL_CHARTS
        ]
        inflight_chart = render_inflight_chart(tuple(self._in_flight_ring))
        samples = render_self_observation(scrape)
        progress = (
            "preparing · Observation Exposition · /abort"
            if scrape.phase in {"", "preparing"}
            else "Load Execution in progress · /abort"
        )
        self.query_one("#live-progress", Static).update(progress)
        self.query_one("#chart-ttft", Static).update(charts[0])
        self.query_one("#chart-tpot", Static).update(charts[1])
        self.query_one("#chart-decode", Static).update(charts[2])
        self.query_one("#chart-inflight", Static).update(inflight_chart)
        self.query_one("#live-samples", Static).update(samples)
        self._displayed = "\n".join(
            [
                progress,
                *(plain(item) for item in (*charts, inflight_chart, samples)),
            ]
        )
        if unofficial:
            self._last_live_display = self._displayed

    def _emit_unofficial_freeze(self) -> None:
        frozen = FrozenUnofficialDisplay(
            snapshot=dict(self._last_unofficial),
            display=self._last_live_display or self._displayed,
        )
        self._had_unofficial_points = False
        self._last_unofficial = {}
        self._last_live_display = ""
        handler = self._on_unofficial_freeze
        if handler is not None:
            handler(frozen)

    def _read_scrape(self) -> str:
        if self._scrape_source is not None:
            return self._scrape_source()
        if self._scrape_url:
            return scrape_exposition(self._scrape_url)
        return ""


def status_bits(phase: Phase, config: ConfigStatus | None = None) -> Text:
    bits: list[tuple[str, str]] = []

    def add(text: str, style: str = "dim") -> None:
        if bits:
            bits.append(("  ·  ", "dim"))
        bits.append((text, style))

    if phase == Phase.BOOT:
        add("--config · --set")
        add("empty=guided")
        add("type /")
        add("/new")
    elif phase == Phase.CONFIG and config is not None:
        add(f"{config.index + 1}/{config.total}", "cyan")
        add(config.contract)
        add(config.title)
        add(config.yaml_path)
        if config.kind == "pick":
            add("type to search")
            if config.multi:
                add("space  enter")
            else:
                add("↑↓  1 2 3  enter")
        else:
            add("enter = default")
        add("/back")
        add("esc")
    elif phase == Phase.READY:
        add("ready", "cyan")
        add("/run")
        add("/edit")
        add("/back")
        add("/save")
        add("/new")
    elif phase == Phase.PREPARING:
        add("preparing", "yellow")
        add("/abort")
    elif phase == Phase.RUNNING:
        add("running", "green")
        add("/abort")
    elif phase == Phase.SUMMARY:
        add("summary", "cyan")
        add("PageUp history")
        add("/run")
        add("/edit")
        add("/new")
    else:
        add(phase.value)
    return Text.assemble(*bits)
