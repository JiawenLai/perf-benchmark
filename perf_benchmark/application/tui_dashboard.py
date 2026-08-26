"""Terminal Run Host adapter over the shared Web Run Control path."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from perf_benchmark.application.web_dashboard import WebRunManager, WebRunRecord
from perf_benchmark.config.loader import resolve_definition_paths


def load_definition_mapping(path: str | Path) -> dict[str, Any]:
    config_path = Path(path).resolve()
    if config_path.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError("TUI Definition must use a .yaml or .yml extension")
    loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("Benchmark Definition must be a mapping")
    resolve_definition_paths(loaded, base_dir=config_path.parent)
    return loaded


def latest_online_observation(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    for trial in reversed(snapshot.get("trials") or ()):
        for item in trial.get("diagnostics") or ():
            if not isinstance(item, dict):
                continue
            observation = item.get("online_observation")
            if isinstance(observation, dict):
                return observation
    return None


def format_observation_line(observation: dict[str, Any] | None) -> str:
    if not observation:
        return "observation: (none)"
    if observation.get("phase") != "measured":
        return f"observation: phase={observation.get('phase', '?')}"
    unavailable = observation.get("unavailable") or {}

    def field(name: str, label: str, render) -> str:
        if name in unavailable or observation.get(name) is None:
            return f"{label}=n/a"
        return f"{label}={render(observation[name])}"

    in_flight = observation.get("in_flight")
    inflight = (
        "inflight=n/a"
        if in_flight is None
        else f"inflight={in_flight}/{observation.get('max_in_flight') or '?'}"
    )
    healthy = observation.get("client_healthy")
    health = (
        "health=n/a"
        if healthy is None
        else (
            "health=ok"
            if healthy
            else "health=fail:" + ",".join(observation.get("failing_checks") or ())
        )
    )
    return " · ".join(
        (
            field("process_rss_bytes", "rss_b", lambda v: f"{int(v)}"),
            field("process_cpu_percent", "cpu", lambda v: f"{float(v):.1f}%"),
            field("fd_utilization", "fd", lambda v: f"{float(v):.2f}"),
            inflight,
            field("event_loop_lag_ms", "loop_ms", lambda v: f"{float(v):.1f}"),
            field("dispatch_lag_ms", "dispatch_ms", lambda v: f"{float(v):.1f}"),
            health,
        )
    )


class TuiRunHost:
    """In-process Run Host that reuses WebRunManager create/cancel/snapshot."""

    def __init__(self, state_dir: Path) -> None:
        self.manager = WebRunManager(state_dir)
        self.active_run_id: str | None = None

    async def start_definition(self, path: str | Path) -> WebRunRecord:
        record = await self.manager.create(
            {"runtime": "python", "config": load_definition_mapping(path)}
        )
        self.active_run_id = record.run_id
        return record

    async def cancel_active(self) -> WebRunRecord | None:
        if self.active_run_id is None:
            return None
        return await self.manager.cancel(self.active_run_id)

    async def snapshot_active(self) -> dict[str, Any] | None:
        if self.active_run_id is None:
            return None
        return await self.manager.snapshot(self.active_run_id)


def run_tui(*, state_dir: Path, config: Path | None = None) -> None:
    try:
        from textual.app import App, ComposeResult
        from textual.containers import Horizontal, Vertical
        from textual.widgets import Button, Footer, Header, Input, Label, Static
    except ImportError as error:
        raise SystemExit(
            "Textual is required for `perf-benchmark tui`. Install with: uv sync --extra tui"
        ) from error

    host = TuiRunHost(state_dir)

    class BenchmarkTui(App[None]):
        CSS = """
        Screen { layout: vertical; }
        #path { width: 1fr; }
        #status, #observation { height: auto; margin: 1 0; }
        """
        BINDINGS = [("q", "quit", "Quit")]

        def compose(self) -> ComposeResult:
            yield Header()
            with Vertical():
                with Horizontal():
                    yield Input(
                        value=str(config) if config else "",
                        placeholder="Benchmark Definition YAML path",
                        id="path",
                    )
                    yield Button("Start", id="start", variant="success")
                    yield Button("Cancel", id="cancel", variant="error")
                yield Label("Run: (none)", id="status")
                yield Static("observation: (none)", id="observation")
            yield Footer()

        def on_mount(self) -> None:
            self.set_interval(0.5, self.refresh_snapshot)

        async def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "start":
                path = self.query_one("#path", Input).value.strip()
                if not path:
                    self.query_one("#status", Label).update("Run: missing definition path")
                    return
                try:
                    record = await host.start_definition(path)
                except Exception as exc:
                    self.query_one("#status", Label).update(f"Run: start failed: {exc}")
                    return
                self.query_one("#status", Label).update(
                    f"Run: {record.run_id} · {record.state.value}"
                )
            elif event.button.id == "cancel":
                record = await host.cancel_active()
                if record is None:
                    self.query_one("#status", Label).update("Run: (none)")
                    return
                self.query_one("#status", Label).update(
                    f"Run: {record.run_id} · {record.state.value}"
                )

        async def refresh_snapshot(self) -> None:
            snapshot = await host.snapshot_active()
            if snapshot is None:
                return
            self.query_one("#status", Label).update(
                f"Run: {snapshot.get('run_id')} · {snapshot.get('state')}"
            )
            observation = latest_online_observation(snapshot)
            self.query_one("#observation", Static).update(format_observation_line(observation))

    BenchmarkTui().run()


__all__ = [
    "TuiRunHost",
    "format_observation_line",
    "latest_online_observation",
    "load_definition_mapping",
    "run_tui",
]
