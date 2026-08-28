"""TUI Host live strip: Observation Exposition scrape + unofficial AM charts."""

from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from io import StringIO

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from perf_benchmark.application.observability.unofficial_live_series import UnofficialLiveSeries
from perf_benchmark.core.models import MetricName

MVP_GAUGES = (
    "in_flight",
    "max_in_flight",
    "process_rss_bytes",
    "process_cpu_percent",
    "dispatch_lag_ms",
    "feed_starvation_ms",
    "client_healthy",
)
UNAVAILABLE = "unavailable"
WAITING = "waiting"
UNOFFICIAL_CHARTS = (
    ("ttft", "TTFT", "ms"),
    ("tpot", "TPOT", "ms"),
    (MetricName.DECODE_THROUGHPUT.value, "Decode", "tok/s"),
)


@dataclass(frozen=True, slots=True)
class ExpositionScrape:
    gauges: Mapping[str, float | None]
    finished: Mapping[str, int]
    phase: str = ""


def parse_exposition_text(body: str) -> ExpositionScrape:
    gauges = {
        name: _metric_value(body, f"perf_benchmark_{name}") for name in MVP_GAUGES
    }
    finished: dict[str, int] = {}
    prefix = "perf_benchmark_attempts_finished_total"
    phase = ""
    for line in body.splitlines():
        if line.startswith("perf_benchmark_trial_info") and 'phase="' in line:
            phase = line.split('phase="', 1)[1].split('"', 1)[0]
        if not line.startswith(prefix):
            continue
        outcome = "unknown"
        if 'outcome="' in line:
            outcome = line.split('outcome="', 1)[1].split('"', 1)[0]
        try:
            count = int(float(line.rsplit(" ", 1)[1]))
        except (IndexError, ValueError):
            continue
        finished[outcome] = count
    return ExpositionScrape(gauges=gauges, finished=finished, phase=phase)


def _metric_value(body: str, name: str) -> float | None:
    for line in body.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        head, _, tail = line.partition(" ")
        metric = head.split("{", 1)[0]
        if metric != name:
            continue
        try:
            return float(tail.strip().split()[0])
        except (IndexError, ValueError):
            return None
    return None


def scrape_exposition(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=0.4) as response:
            return response.read().decode()
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        return ""


def unofficial_snapshot() -> Mapping[str, tuple[float, ...]]:
    series = UnofficialLiveSeries.active()
    if series is None:
        return {}
    return dict(series.snapshot())


def render_self_observation(scrape: ExpositionScrape) -> Table:
    table = Table(
        title="Self-observation · Observation Exposition",
        box=None,
        padding=(0, 1),
        expand=True,
    )
    table.add_column("Gauge", style="dim")
    table.add_column("Value", justify="right")
    preparing = scrape.phase in {"", "preparing"}
    for name in MVP_GAUGES:
        table.add_row(name, _format_gauge(name, scrape.gauges.get(name), preparing=preparing))
    for outcome, count in sorted(scrape.finished.items()):
        table.add_row(f"finished_{outcome}", str(count))
    return table


def _format_gauge(name: str, value: float | None, *, preparing: bool = False) -> str:
    if value is None:
        return WAITING if preparing else UNAVAILABLE
    if name == "client_healthy":
        return "healthy" if value else "unhealthy"
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):.12g}"


def render_unofficial_chart(label: str, unit: str, points: tuple[float, ...]) -> Panel:
    if points:
        last = f"{points[-1]:.4g} {unit}"
        spark = _sparkline(points)
    else:
        last = WAITING
        spark = "(waiting for completed requests)"
    return Panel(
        Text(spark),
        title=f"{label} unofficial AM · {last}",
        border_style="green",
        padding=(0, 0),
    )


def render_inflight_chart(points: tuple[float, ...]) -> Panel:
    if points:
        last = f"{points[-1]:.4g}"
        spark = _sparkline(points)
    else:
        last = WAITING
        spark = "(waiting for Observation Exposition)"
    return Panel(
        Text(spark),
        title=f"in-flight · Observation Exposition · {last}",
        border_style="cyan",
        padding=(0, 0),
    )


def _sparkline(points: tuple[float, ...], width: int = 32) -> str:
    blocks = "▁▂▃▄▅▆▇█"
    sampled = _resample(points, width)
    if not sampled:
        return ""
    lo, hi = min(sampled), max(sampled)
    span = hi - lo if hi != lo else 1.0
    chars: list[str] = []
    for value in sampled:
        idx = int((value - lo) / span * (len(blocks) - 1))
        chars.append(blocks[max(0, min(len(blocks) - 1, idx))])
    return "".join(chars)


def _resample(points: tuple[float, ...], width: int) -> tuple[float, ...]:
    if len(points) <= width:
        return points
    last = len(points) - 1
    return tuple(points[int(i * last / (width - 1))] for i in range(width))


def plain(renderable: object) -> str:
    if isinstance(renderable, str):
        return renderable
    buffer = StringIO()
    Console(file=buffer, width=120, force_terminal=False, color_system=None).print(
        renderable
    )
    return buffer.getvalue().rstrip()
