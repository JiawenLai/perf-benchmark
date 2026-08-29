from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from perf_benchmark.application.run.run_service import HeadlessRunService
from perf_benchmark.config.loader import load_benchmark
from perf_benchmark.tui import BenchTui, LaunchOptions, Phase


EXAMPLE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "examples"
    / "full-independent-closed-loop-chat.yaml"
)
CONCURRENCY_SET = "plugins.2.config.concurrency=4"
GUIDED_PORT = 19119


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


async def _wait_until(pilot, predicate, *, ticks: int = 40) -> None:
    for _ in range(ticks):
        await pilot.pause(0.05)
        if predicate():
            return
    raise AssertionError("condition not met")


@pytest.mark.asyncio
async def test_first_bind_failure_guides_then_run_proceeds(tmp_path: Path) -> None:
    probes: list[tuple[str, int]] = []

    def bind_hook(host: str, port: int) -> None:
        probes.append((host, port))
        if len(probes) == 1:
            raise RuntimeError(
                f"observation exposition failed to bind {host}:{port} "
                "(address already in use); check quality.observation_exposition"
            )

    received: list[object] = []

    async def runner(config, run_id=None):
        received.append(config)
        return _projection_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE), sets=(CONCURRENCY_SET,)),
        run_service=HeadlessRunService(runner),
        bind_hook=bind_hook,
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        assert app.phase == Phase.READY
        await pilot.press(*"/run")
        await pilot.press("enter")
        await _wait_until(pilot, lambda: app.query_one("#ask").display is True)
        assert app.phase == Phase.PREPARING
        assert not received
        assert probes == [("127.0.0.1", 9108)]
        text = app.transcript_plain()
        assert "failed to bind" in text
        assert "127.0.0.1:9108" in text
        app.query_one("#composer").value = f"127.0.0.1:{GUIDED_PORT}"
        await pilot.press("enter")
        await _wait_until(pilot, lambda: app.phase == Phase.SUMMARY)
        assert received, "Headless Run Service runner was not called"
        exposition = received[0].chassis.quality.observation_exposition
        assert exposition is not None
        assert exposition.host == "127.0.0.1"
        assert exposition.port == GUIDED_PORT
        assert app._effective is not None
        saved = app._effective.chassis.quality.observation_exposition
        assert saved is not None
        assert saved.host == "127.0.0.1"
        assert saved.port == GUIDED_PORT
        assert probes == [("127.0.0.1", 9108), ("127.0.0.1", GUIDED_PORT)]
        assert app.query_one("#ask").display is False
        dest = tmp_path / "guided-expo.yaml"
        app.query_one("#composer").value = f"/save {dest}"
        await pilot.press("enter")
        await _wait_until(pilot, dest.is_file)
        payload = yaml.safe_load(dest.read_text(encoding="utf-8"))
        expo = payload["benchmark"]["quality"]["observation_exposition"]
        assert expo["host"] == "127.0.0.1"
        assert expo["port"] == GUIDED_PORT
        compiled = load_benchmark(dest)
        assert compiled.chassis.quality.observation_exposition is not None
        assert compiled.chassis.quality.observation_exposition.port == GUIDED_PORT


@pytest.mark.asyncio
async def test_second_bind_failure_blocks_run() -> None:
    def bind_hook(host: str, port: int) -> None:
        raise RuntimeError(
            f"observation exposition failed to bind {host}:{port} "
            "(address already in use); check quality.observation_exposition"
        )

    received: list[object] = []

    async def runner(config, run_id=None):
        received.append(config)
        return _projection_result()

    app = BenchTui(
        launch=LaunchOptions(config=str(EXAMPLE), sets=(CONCURRENCY_SET,)),
        run_service=HeadlessRunService(runner),
        bind_hook=bind_hook,
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(0.05)
        await pilot.press(*"/run")
        await pilot.press("enter")
        await _wait_until(pilot, lambda: app.query_one("#ask").display is True)
        assert app.phase == Phase.PREPARING
        app.query_one("#composer").value = f"127.0.0.1:{GUIDED_PORT}"
        await pilot.press("enter")
        await _wait_until(pilot, lambda: app.phase == Phase.READY)
        assert not received
        assert app.phase == Phase.READY
        text = app.transcript_plain()
        assert "failed to bind" in text
        assert f"127.0.0.1:{GUIDED_PORT}" in text
        assert app.query_one("#ask").display is False
        assert app.phase != Phase.RUNNING
        assert app.phase != Phase.SUMMARY
        assert app._effective is not None
        saved = app._effective.chassis.quality.observation_exposition
        assert saved is not None
        assert saved.port == GUIDED_PORT
