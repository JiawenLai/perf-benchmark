from __future__ import annotations

import pytest

from perf_benchmark.application.run.run_service import HeadlessRunRequest, HeadlessRunService


@pytest.mark.asyncio
async def test_headless_run_service_delegates_one_shot_execution() -> None:
    calls = []

    async def runner(config, run_id=None):
        calls.append(config)
        return "result"

    request = HeadlessRunRequest(config="config")
    result = await HeadlessRunService(runner).execute(request)

    assert result == "result"
    assert calls == ["config"]

