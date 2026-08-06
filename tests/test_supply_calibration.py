from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.config import FixedConcurrencyConfig, RequestRateConfig, SelectionConfigModel
from perf_benchmark.core.errors import SupplyCalibrationError
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.calibration import calibrate_supply


def _selection(tmp_path: Path, count: int, text_bytes: int = 4096):
    source = tmp_path / "requests.jsonl"
    content = "x" * text_bytes
    with source.open("w", encoding="utf-8") as stream:
        for index in range(count):
            stream.write(
                json.dumps(
                    {
                        "id": f"request-{index}",
                        "messages": [{"role": "user", "content": content}],
                    }
                )
                + "\n"
            )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared"))
    return configured_selection_assembly(
        tmp_path / "selection", SelectionConfigModel()
    ).apply(prepared, run_id="calibration")


@pytest.mark.asyncio
async def test_supply_calibration_qualifies_full_text_path_within_ten_seconds(
    tmp_path: Path,
) -> None:
    result = await calibrate_supply(
        _selection(tmp_path, 256),
        FeedPlan(max_units=64, max_bytes=1024 * 1024),
        FixedConcurrencyConfig(concurrency=4),
    )

    assert result.passed is True
    assert result.duration_s < 10
    assert result.row_headroom >= 2
    assert result.byte_headroom >= 2
    assert result.rows_per_s >= 40_000


@pytest.mark.asyncio
async def test_supply_calibration_failure_retains_actionable_receipt(
    tmp_path: Path,
) -> None:
    with pytest.raises(SupplyCalibrationError, match="required") as captured:
        await calibrate_supply(
            _selection(tmp_path, 8, 128),
            FeedPlan(max_units=4, max_bytes=64 * 1024),
            RequestRateConfig(
                request_rate=1_000_000_000,
                max_in_flight_requests=1,
            ),
        )

    receipt = captured.value.calibration
    assert receipt.passed is False
    assert receipt.duration_s < 10
    assert receipt.rows > 0
