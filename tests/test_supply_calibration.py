from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.config import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    RequestRateConfig,
    SelectionConfigModel,
    ZeroThinkTimeConfig,
)
from perf_benchmark.core.errors import SupplyCalibrationError
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.pipeline.calibration import calibrate_supply


def _selection(tmp_path: Path, count: int, text_bytes: int = 4096):
    tmp_path.mkdir(parents=True, exist_ok=True)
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


def _media_selection(tmp_path: Path, count: int, media_bytes: int):
    tmp_path.mkdir(parents=True, exist_ok=True)
    media = tmp_path / "payload.png"
    png_header = b"\x89PNG\r\n\x1a\n"
    media.write_bytes(png_header + b"x" * (media_bytes - len(png_header)))
    source = tmp_path / "media-requests.jsonl"
    with source.open("w", encoding="utf-8") as stream:
        for index in range(count):
            stream.write(
                json.dumps(
                    {
                        "id": f"media-{index}",
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": "inspect"},
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": str(media)},
                                    },
                                ],
                            }
                        ],
                    }
                )
                + "\n"
            )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "media-prepared"))
    return configured_selection_assembly(
        tmp_path / "media-selection", SelectionConfigModel()
    ).apply(prepared, run_id="media-calibration")


def _turn_selection(
    tmp_path: Path, sessions: int, turns_per_session: int, text_bytes: int
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = tmp_path / "turns.jsonl"
    content = "x" * text_bytes
    with source.open("w", encoding="utf-8") as stream:
        for session in range(sessions):
            for turn in range(turns_per_session):
                stream.write(
                    json.dumps(
                        {
                            "id": f"turn-{session}-{turn}",
                            "conversation_id": f"session-{session}",
                            "token_name": f"user-{session}",
                            "created": turn,
                            "messages": [{"role": "user", "content": content}],
                        }
                    )
                    + "\n"
                )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), ConversationTraceBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "turn-prepared"))
    return configured_selection_assembly(
        tmp_path / "turn-selection", SelectionConfigModel()
    ).apply(prepared, run_id="turn-calibration")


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
async def test_confirmed_supply_profile_staircase_completes_within_ten_seconds(
    tmp_path: Path,
) -> None:
    started = time.perf_counter()
    profiles = (
        (
            "4-kib-text",
            _selection(tmp_path / "text-4k", 256, 4 * 1024),
            FeedPlan(max_units=64, max_bytes=1024 * 1024),
            FixedConcurrencyConfig(concurrency=4),
            40_000,
            160 * 1024 * 1024,
        ),
        (
            "128-kib-text",
            _selection(tmp_path / "text-128k", 16, 128 * 1024),
            FeedPlan(max_units=4, max_bytes=1024 * 1024),
            FixedConcurrencyConfig(concurrency=4),
            4_000,
            500 * 1024 * 1024,
        ),
        (
            "2-mib-multimodal",
            _media_selection(tmp_path / "media", 4, 2 * 1024 * 1024),
            FeedPlan(max_units=2, max_bytes=8 * 1024 * 1024),
            FixedConcurrencyConfig(concurrency=4),
            200,
            400 * 1024 * 1024,
        ),
        (
            "16-kib-dynamic-turns",
            _turn_selection(tmp_path / "turns", 32, 4, 16 * 1024),
            FeedPlan(max_units=8, max_bytes=1024 * 1024),
            FixedActiveSessionsConfig(
                active_sessions=4,
                max_in_flight_requests=4,
                think_time=ZeroThinkTimeConfig(),
            ),
            10_000,
            160 * 1024 * 1024,
        ),
    )

    for name, selection, plan, workload, minimum_rows, minimum_bytes in profiles:
        result = await calibrate_supply(selection, plan, workload)
        assert result.passed is True, name
        assert result.rows_per_s >= minimum_rows, name
        assert result.bytes_per_s >= minimum_bytes, name

    assert time.perf_counter() - started < 10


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
