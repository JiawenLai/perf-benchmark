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

EXAMPLE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "examples"
    / "full-independent-closed-loop-chat.yaml"
)

# Unofficial AM last values (ns → ms). Distinct from Projection P50s below.
UNOFFICIAL_TTFT_NS = (7_500_000, 13_250_000)
UNOFFICIAL_TTFT_MS = ("7.5", "13.25")
PROJECTION_P50 = (111, 222)
PROJECTION_OFFERED = (100, 200)
PROJECTION_SUCCEEDED = (90, 180)


def _noop_bind(host: str, port: int) -> None:
    return None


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


def _trial(*, trial_id: str, concurrency: int, offered: int, succeeded: int, p50: int):
    summary = SimpleNamespace(
        window_metrics={
            "overall": {
                "offered": {"value": offered},
                "succeeded": {"value": succeeded},
                "failed": {"value": offered - succeeded},
                "ttft": {"p50": p50, "n": 8},
                "tpot": {"p50": p50 + 1, "n": 8},
                "decode_throughput": {"p50": p50 + 2, "n": 8},
            }
        }
    )
    return SimpleNamespace(
        trial_id=trial_id,
        summary=summary,
        workload=SimpleNamespace(kind="closed-loop", concurrency=concurrency),
    )


def _two_point_result():
    return SimpleNamespace(
        run_id="run-sweep",
        trials=(
            _trial(
                trial_id="trial-01",
                concurrency=8,
                offered=PROJECTION_OFFERED[0],
                succeeded=PROJECTION_SUCCEEDED[0],
                p50=PROJECTION_P50[0],
            ),
            _trial(
                trial_id="trial-02",
                concurrency=16,
                offered=PROJECTION_OFFERED[1],
                succeeded=PROJECTION_SUCCEEDED[1],
                p50=PROJECTION_P50[1],
            ),
        ),
        result_db=None,
        result_projection=object(),
        capacity_search=None,
    )


async def _pump_live(app: BenchTui) -> None:
    await asyncio.sleep(0)
    live = app.query_one("#live", LiveStrip)
    live.refresh_live()
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_definition_sweep_archives_unofficial_and_compares_projection() -> None:
    execute_calls: list[int] = []
    box: dict[str, BenchTui] = {}

    async def runner(config, run_id=None):
        execute_calls.append(1)
        app = box["app"]
        unofficial_last: list[float] = []

        for i, first_ns in enumerate(UNOFFICIAL_TTFT_NS):
            series = UnofficialLiveSeries()
            series.offer(
                _completed(
                    f"r{i}",
                    started=0,
                    first=first_ns,
                    completed=first_ns + 2_000_000,
                )
            )
            series.activate()
            await _pump_live(app)
            snap = series.snapshot()
            unofficial_last.append(snap["ttft"][-1])
            series.discard()
            await _pump_live(app)

        assert unofficial_last == [7.5, 13.25]
        return _two_point_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE)),
        run_service=HeadlessRunService(runner),
        bind_hook=_noop_bind,
    )
    box["app"] = app
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press(*"/run")
        await pilot.press("enter")
        for _ in range(80):
            await pilot.pause(0.05)
            if app.phase == Phase.SUMMARY:
                break
        assert app.phase == Phase.SUMMARY
        assert execute_calls == [1], "Sweep Points must share one Headless Run Service execute()"

        text = app.transcript_plain()
        folded = text.casefold()
        assert "unofficial" in folded
        assert "frozen" in folded
        assert "display-only" in folded or "display only" in folded
        frozen_marks = folded.count("frozen") + folded.count("display-only")
        assert frozen_marks >= 2
        assert UNOFFICIAL_TTFT_MS[0] in text
        assert UNOFFICIAL_TTFT_MS[1] in text
        assert str(PROJECTION_OFFERED[0]) in text
        assert str(PROJECTION_OFFERED[1]) in text
        assert str(PROJECTION_SUCCEEDED[0]) in text
        assert str(PROJECTION_SUCCEEDED[1]) in text
        assert str(PROJECTION_P50[0]) in text
        assert str(PROJECTION_P50[1]) in text

        compare_at = folded.find("sweep compare")
        assert compare_at >= 0
        compare = text[compare_at:]
        compare_folded = compare.casefold()
        assert "projection" in compare_folded
        assert str(PROJECTION_P50[0]) in compare
        assert str(PROJECTION_P50[1]) in compare
        assert str(PROJECTION_OFFERED[0]) in compare
        assert str(PROJECTION_OFFERED[1]) in compare
        assert "c=8" in compare or "trial-01" in compare
        assert "c=16" in compare or "trial-02" in compare
        assert UNOFFICIAL_TTFT_MS[0] not in compare
        assert UNOFFICIAL_TTFT_MS[1] not in compare


@pytest.mark.asyncio
async def test_composer_rejects_comma_separated_concurrency() -> None:
    app = BenchTui()
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.BOOT
        line = f"/perf-benchmark --config {EXAMPLE} --workload.concurrency=8,16,32"
        app.query_one("#composer").value = line
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert app.phase == Phase.BOOT
        text = app.transcript_plain().casefold()
        assert "concurrency" in text
        assert "8,16,32" not in app.plan_text()
        assert app._effective is None

        app.query_one("#composer").value = "/perf-benchmark --concurrency 8,16,32"
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert app.phase == Phase.BOOT
        text = app.transcript_plain().casefold()
        assert "concurrency" in text
        assert "not direct cli" in text or "single integer" in text
