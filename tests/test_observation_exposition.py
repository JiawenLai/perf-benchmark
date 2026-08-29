from __future__ import annotations

import time
import urllib.error
import urllib.request

import pytest

from perf_benchmark.application.observability.observation_exposition import ObservationExposition
from perf_benchmark.application.observability.telemetry import OnlineObservation
from perf_benchmark.cli.commands.observe import scrape_observation
from perf_benchmark.results.quality_config import ObservationExpositionConfig, QualityConfig


def test_quality_config_disables_exposition_by_default() -> None:
    assert QualityConfig().observation_exposition is None


def test_exposition_disabled_by_default_has_no_listener() -> None:
    exposition = ObservationExposition(None)
    assert exposition.enabled is False
    assert exposition.scrape_url is None
    exposition.start()
    exposition.stop()


def test_exposition_serves_prometheus_text_with_info_and_mvp_gauges() -> None:
    config = ObservationExpositionConfig(host="127.0.0.1", port=0)
    exposition = ObservationExposition(config)
    exposition.start()
    try:
        assert exposition.enabled is True
        assert exposition.scrape_url is not None
        exposition.set_identity(run_id="run-a", trial_id="trial-b", phase="measured")
        exposition.update(
            OnlineObservation(
                run_id="run-a",
                trial_id="trial-b",
                phase="measured",
                process_rss_bytes=4096.0,
                process_cpu_percent=12.0,
                dispatch_lag_ms=3.5,
                in_flight=2,
                max_in_flight=8,
                feed_starvation_ms=1.0,
                client_healthy=True,
            )
        )
        exposition.note_finished(outcome="success")
        exposition.note_finished(outcome="failed")
        body = _get(exposition.scrape_url)
        assert "text/plain" in _content_type(exposition.scrape_url)
        assert "perf_benchmark_run_info" in body
        assert 'run_id="run-a"' in body
        assert "perf_benchmark_trial_info" in body
        assert 'trial_id="trial-b"' in body
        assert 'perf_benchmark_in_flight{phase="measured"} 2' in body
        assert 'perf_benchmark_max_in_flight{phase="measured"} 8' in body
        assert 'perf_benchmark_process_rss_bytes{phase="measured"} 4096' in body
        assert 'perf_benchmark_dispatch_lag_ms{phase="measured"} 3.5' in body
        assert 'perf_benchmark_feed_starvation_ms{phase="measured"} 1' in body
        assert 'perf_benchmark_client_healthy{phase="measured"} 1' in body
        assert 'perf_benchmark_attempts_finished_total{outcome="success",phase="measured"} 1' in body
        assert 'perf_benchmark_attempts_finished_total{outcome="failed",phase="measured"} 1' in body
        assert "run_id=" not in body.split("perf_benchmark_in_flight")[1].split("\n")[0]
        assert "quantile" not in body
        assert "ttft" not in body.lower()
    finally:
        exposition.stop()


def test_exposition_seeds_in_flight_zero_before_update() -> None:
    exposition = ObservationExposition(ObservationExpositionConfig(host="127.0.0.1", port=0))
    exposition.start()
    try:
        body = _get(exposition.scrape_url)
        assert 'perf_benchmark_in_flight{phase="preparing"} 0' in body
        assert "perf_benchmark_process_rss_bytes" not in body
    finally:
        exposition.stop()


def test_exposition_omits_unavailable_gauges() -> None:
    exposition = ObservationExposition(ObservationExpositionConfig(host="127.0.0.1", port=0))
    exposition.start()
    try:
        exposition.update(
            OnlineObservation(
                run_id="run",
                trial_id="trial",
                phase="measured",
                in_flight=1,
                max_in_flight=2,
                unavailable={"process_rss_bytes": "host_telemetry_unavailable"},
            )
        )
        body = _get(exposition.scrape_url)
        assert 'perf_benchmark_in_flight{phase="measured"} 1' in body
        assert "perf_benchmark_process_rss_bytes" not in body
    finally:
        exposition.stop()


def test_exposition_bind_failure_is_visible() -> None:
    holder = ObservationExposition(ObservationExpositionConfig(host="127.0.0.1", port=0))
    holder.start()
    try:
        port = int(holder.scrape_url.rsplit(":", 1)[1].split("/", 1)[0])
        conflict = ObservationExposition(
            ObservationExpositionConfig(host="127.0.0.1", port=port)
        )
        with pytest.raises(RuntimeError, match="failed to bind"):
            conflict.start()
    finally:
        holder.stop()


def test_observe_requires_enabled_exposition_endpoint() -> None:
    with pytest.raises(RuntimeError, match="observation exposition"):
        scrape_observation("http://127.0.0.1:1/metrics")


def test_observe_scrapes_live_exposition() -> None:
    exposition = ObservationExposition(ObservationExpositionConfig(host="127.0.0.1", port=0))
    exposition.start()
    try:
        exposition.set_identity(run_id="r", trial_id="t", phase="measured")
        exposition.update(
            OnlineObservation(
                run_id="r",
                trial_id="t",
                phase="measured",
                in_flight=3,
                max_in_flight=4,
                client_healthy=False,
            )
        )
        body = scrape_observation(exposition.scrape_url)
        assert 'perf_benchmark_in_flight{phase="measured"} 3' in body
        assert 'perf_benchmark_client_healthy{phase="measured"} 0' in body
    finally:
        exposition.stop()


def test_observe_panel_marks_absent_gauges_as_na(capsys) -> None:
    from perf_benchmark.cli.commands.observe import _print_mvp

    body = (
        'perf_benchmark_run_info{run_id="r"} 1\n'
        'perf_benchmark_trial_info{trial_id="t",phase="measured"} 1\n'
        'perf_benchmark_in_flight{phase="measured"} 3\n'
        'perf_benchmark_attempts_finished_total{outcome="success",phase="measured"} 1\n'
        "perf_benchmark_telemetry_dropped_total 0\n"
    )
    _print_mvp(body)
    out = capsys.readouterr().out
    assert "run=r trial=t phase=measured" in out
    assert "in_flight                3" in out
    assert "process_rss_bytes        n/a" in out
    assert "client_healthy           n/a" in out


def _get(url: str) -> str:
    deadline = time.time() + 2.0
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5) as response:
                return response.read().decode()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last_error = error
            time.sleep(0.02)
    raise AssertionError(f"metrics endpoint not ready: {last_error}")


def _content_type(url: str) -> str:
    with urllib.request.urlopen(url, timeout=0.5) as response:
        return response.headers.get("Content-Type", "")
