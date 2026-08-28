from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.application.run.run_service import HeadlessRunService
from perf_benchmark.application.observability.unofficial_live_series import UnofficialLiveSeries
from perf_benchmark.core.events import EventEnvelope, RequestCompleted, RunPhase
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.tui import BenchTui, LaunchOptions, Phase
from perf_benchmark.tui.chrome import LiveStrip
from perf_benchmark.tui.live import (
    parse_exposition_text,
    plain,
    render_inflight_chart,
    render_self_observation,
    render_unofficial_chart,
)

EXAMPLE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "examples"
    / "full-independent-closed-loop-chat.yaml"
)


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


def _metrics_text(
    *,
    in_flight: str | None = None,
    max_in_flight: str | None = None,
    process_rss_bytes: str | None = None,
    process_cpu_percent: str | None = None,
    dispatch_lag_ms: str | None = None,
    feed_starvation_ms: str | None = None,
    client_healthy: str | None = None,
    extra: str = "",
) -> str:
    lines = [
        'perf_benchmark_run_info{run_id="run-tui"} 1',
        'perf_benchmark_trial_info{trial_id="trial-01",phase="measured"} 1',
    ]
    mapping = {
        "in_flight": in_flight,
        "max_in_flight": max_in_flight,
        "process_rss_bytes": process_rss_bytes,
        "process_cpu_percent": process_cpu_percent,
        "dispatch_lag_ms": dispatch_lag_ms,
        "feed_starvation_ms": feed_starvation_ms,
        "client_healthy": client_healthy,
    }
    for name, value in mapping.items():
        if value is None:
            continue
        lines.append(f'perf_benchmark_{name}{{phase="measured"}} {value}')
    lines.append(
        'perf_benchmark_attempts_finished_total{outcome="success",phase="measured"} 4'
    )
    if extra:
        lines.append(extra.rstrip("\n"))
    return "\n".join(lines) + "\n"


async def _run_until_running(pilot, app: BenchTui) -> LiveStrip:
    await pilot.pause(0.05)
    await pilot.press(*"/run")
    await pilot.press("enter")
    for _ in range(40):
        await pilot.pause(0.05)
        if app.phase == Phase.RUNNING:
            break
    assert app.phase == Phase.RUNNING
    return app.query_one("#live", LiveStrip)


def _noop_bind(host: str, port: int) -> None:
    return None


@pytest.mark.asyncio
async def test_live_strip_self_observation_follows_scrape_fixture() -> None:
    release = asyncio.Event()
    fixture = {
        "body": _metrics_text(in_flight="3", process_rss_bytes="4096"),
    }

    async def runner(config, run_id=None):
        await release.wait()
        return _projection_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE)),
        run_service=HeadlessRunService(runner),
        bind_hook=_noop_bind,
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        live = app.query_one("#live", LiveStrip)
        live.use_scrape(lambda: fixture["body"])
        live = await _run_until_running(pilot, app)
        live.refresh_live()
        first = live.displayed_text()
        assert "in_flight" in first
        assert "3" in first
        assert "4096" in first
        for _ in range(20):
            await pilot.pause(0.05)
            if "scrape http://" in app.query_one("#composer").placeholder:
                break
        assert "running" in app.query_one("#composer").placeholder
        assert "scrape http://" in app.query_one("#composer").placeholder
        assert "/abort" in app.query_one("#composer").placeholder
        cpu_line = next(
            line for line in first.splitlines() if "process_cpu_percent" in line
        )
        assert "unavailable" in cpu_line
        assert not cpu_line.rstrip().endswith("0")

        fixture["body"] = _metrics_text(
            in_flight="11",
            process_rss_bytes="8192",
            process_cpu_percent="12.5",
        )
        live.refresh_live()
        second = live.displayed_text()
        assert "11" in second
        assert "8192" in second
        assert "12.5" in second
        assert "4096" not in second
        cpu_line = next(
            line for line in second.splitlines() if "process_cpu_percent" in line
        )
        assert "unavailable" not in cpu_line
        release.set()
        for _ in range(40):
            await pilot.pause(0.05)
            if app.phase == Phase.SUMMARY:
                break
        assert app.phase == Phase.SUMMARY


def _spec(request_id: str) -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id=request_id,
        attempt_id=f"{request_id}-a",
        source_request_id=request_id,
        session_id=None,
        turn_id=None,
        input=ChatInput(messages=(Message("user", "x"),)),
        max_output_tokens=8,
    )


def _completed(request_id: str, *, started: int, first: int, completed: int) -> EventEnvelope:
    result = RequestResult(
        spec=_spec(request_id),
        outcome=RequestOutcome.SUCCESS,
        scheduled_offset_ns=started,
        started_offset_ns=started,
        first_output_offset_ns=first,
        completed_offset_ns=completed,
        prompt_tokens=10,
        completion_tokens=5,
    )
    return EventEnvelope(
        f"e-{request_id}",
        1,
        1,
        "run",
        "trial",
        RunPhase.STEADY,
        datetime.now(timezone.utc),
        1,
        RequestCompleted(request_id, result),
    )


@pytest.mark.asyncio
async def test_live_strip_charts_unofficial_am_not_percentiles() -> None:
    series = UnofficialLiveSeries()
    series.offer(_completed("r1", started=0, first=1_000_000, completed=3_000_000))
    series.offer(_completed("r2", started=0, first=3_000_000, completed=5_000_000))
    series.activate()
    release = asyncio.Event()
    fixture = {
        "body": _metrics_text(
            in_flight="7",
            extra='perf_benchmark_ttft{phase="measured"} 99',
        )
    }

    async def runner(config, run_id=None):
        await release.wait()
        return _projection_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE)),
        run_service=HeadlessRunService(runner),
        bind_hook=_noop_bind,
    )
    try:
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause(0.05)
            live = app.query_one("#live", LiveStrip)
            live.use_scrape(lambda: fixture["body"])
            live = await _run_until_running(pilot, app)
            live.refresh_live()
            text = live.displayed_text()
            folded = text.casefold()
            assert "unofficial" in folded
            assert "unofficial am" in folded
            assert "ttft unofficial am · 2 ms" in folded
            assert "tpot" in folded
            assert "decode" in folded
            assert "99" not in text
            assert "p50" not in folded
            assert "p90" not in folded
            assert "p95" not in folded
            assert "p99" not in folded
            assert series.snapshot()["ttft"][-1] == 2.0
            release.set()
            for _ in range(40):
                await pilot.pause(0.05)
                if app.phase == Phase.SUMMARY:
                    break
            assert app.phase == Phase.SUMMARY
    finally:
        series.discard()
        assert UnofficialLiveSeries.active() is None


def test_empty_live_charts_wait_for_samples() -> None:
    unofficial = plain(render_unofficial_chart("TTFT", "ms", ()))
    inflight = plain(render_inflight_chart(()))
    assert "waiting for completed requests" in unofficial
    assert "waiting for Observation Exposition" in inflight
    assert "unofficial am · waiting" in unofficial.casefold()
    assert "unavailable" not in unofficial
    assert "unavailable" not in inflight


def test_preparing_scrape_marks_missing_gauges_waiting() -> None:
    scrape = parse_exposition_text(
        'perf_benchmark_trial_info{trial_id="",phase="preparing"} 1\n'
        'perf_benchmark_in_flight{phase="preparing"} 0\n'
    )
    text = plain(render_self_observation(scrape))
    assert scrape.phase == "preparing"
    assert "in_flight" in text and "0" in text
    assert "waiting" in text
    assert "unavailable" not in text
