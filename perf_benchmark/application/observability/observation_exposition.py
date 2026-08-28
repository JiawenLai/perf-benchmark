"""Chassis Observation Exposition: opt-in Prometheus/OpenMetrics scrape surface."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from perf_benchmark.application.observability.telemetry import OnlineObservation


_MVP_GAUGES = (
    "in_flight",
    "max_in_flight",
    "process_rss_bytes",
    "process_cpu_percent",
    "dispatch_lag_ms",
    "feed_starvation_ms",
    "client_healthy",
)
_METRICS_PATH = "/metrics"
_LOCALHOST = "127.0.0.1"
_WILDCARD_BINDS = frozenset({"0.0.0.0", "::"})
_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


class ObservationExposition:
    """Chassis-owned opt-in `/metrics` for Load Engine self-observation (ADR-0088)."""

    def __init__(self, config) -> None:
        self._config = config
        self._lock = threading.Lock()
        self._run_id = ""
        self._trial_id = ""
        self._phase = ""
        self._gauges: dict[str, float | None] = {name: None for name in _MVP_GAUGES}
        self._finished: dict[str, int] = {}
        self._telemetry_dropped = 0
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def enabled(self) -> bool:
        return self._config is not None

    @property
    def scrape_url(self) -> str | None:
        if self._server is None:
            return None
        host, port = self._server.server_address[:2]
        bind = _LOCALHOST if host in _WILDCARD_BINDS else host
        return f"http://{bind}:{port}{_METRICS_PATH}"

    def start(self) -> None:
        if self._config is None or self._server is not None:
            return
        host = self._config.host
        port = int(self._config.port)
        exposition = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                path = urlparse(self.path).path
                if path != _METRICS_PATH:
                    self.send_error(404)
                    return
                body = exposition.render().encode()
                self.send_response(200)
                self.send_header("Content-Type", _CONTENT_TYPE)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):  # noqa: A003
                return

        try:
            self._server = ThreadingHTTPServer((host, port), Handler)
        except OSError as error:
            raise RuntimeError(
                "observation exposition failed to bind "
                f"{host}:{port} ({error}); check quality.observation_exposition"
            ) from error
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="observation-exposition",
            daemon=True,
        )
        self._thread.start()
        with self._lock:
            if self._gauges["in_flight"] is None:
                self._gauges["in_flight"] = 0.0
        self.set_identity(run_id="", trial_id="", phase="preparing")

    def stop(self) -> None:
        server, thread = self._server, self._thread
        self._server = self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=2.0)

    def set_identity(self, *, run_id: str, trial_id: str, phase: str) -> None:
        with self._lock:
            self._run_id, self._trial_id, self._phase = run_id, trial_id, phase

    def update(self, observation: OnlineObservation) -> None:
        with self._lock:
            self._run_id = observation.run_id
            self._trial_id = observation.trial_id
            self._phase = observation.phase
            mapping = {
                "in_flight": observation.in_flight,
                "max_in_flight": observation.max_in_flight,
                "process_rss_bytes": observation.process_rss_bytes,
                "process_cpu_percent": observation.process_cpu_percent,
                "dispatch_lag_ms": observation.dispatch_lag_ms,
                "feed_starvation_ms": observation.feed_starvation_ms,
                "client_healthy": (
                    None
                    if observation.client_healthy is None
                    else (1.0 if observation.client_healthy else 0.0)
                ),
            }
            for name, value in mapping.items():
                if name in observation.unavailable or value is None:
                    self._gauges[name] = None
                else:
                    self._gauges[name] = float(value)

    def note_finished(self, *, outcome: str) -> None:
        key = outcome.strip().lower() or "unknown"
        with self._lock:
            self._finished[key] = self._finished.get(key, 0) + 1

    def note_telemetry_dropped(self, count: int) -> None:
        with self._lock:
            self._telemetry_dropped = max(self._telemetry_dropped, max(0, int(count)))

    def render(self) -> str:
        with self._lock:
            run_id, trial_id, phase = self._run_id, self._trial_id, self._phase
            gauges = dict(self._gauges)
            finished = dict(self._finished)
            dropped = self._telemetry_dropped
        lines = [
            "# HELP perf_benchmark_run_info Current Run identity for Observation Exposition.",
            "# TYPE perf_benchmark_run_info gauge",
            f'perf_benchmark_run_info{{run_id="{_label(run_id)}"}} 1',
            "# HELP perf_benchmark_trial_info Current Trial identity for Observation Exposition.",
            "# TYPE perf_benchmark_trial_info gauge",
            (
                f'perf_benchmark_trial_info{{trial_id="{_label(trial_id)}",'
                f'phase="{_label(phase)}"}} 1'
            ),
        ]
        for name in _MVP_GAUGES:
            value = gauges[name]
            if value is None:
                continue
            lines.append(f"# TYPE perf_benchmark_{name} gauge")
            lines.append(
                f'perf_benchmark_{name}{{phase="{_label(phase)}"}} {_format_value(value)}'
            )
        lines.append("# TYPE perf_benchmark_attempts_finished_total counter")
        if finished:
            for outcome, count in sorted(finished.items()):
                lines.append(
                    f'perf_benchmark_attempts_finished_total{{outcome="{_label(outcome)}",'
                    f'phase="{_label(phase)}"}} {count}'
                )
        else:
            lines.append(
                f'perf_benchmark_attempts_finished_total{{outcome="success",'
                f'phase="{_label(phase)}"}} 0'
            )
        lines.append("# TYPE perf_benchmark_telemetry_dropped_total counter")
        lines.append(f"perf_benchmark_telemetry_dropped_total {dropped}")
        return "\n".join(lines) + "\n"


def _label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_value(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):.12g}"
