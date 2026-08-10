from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.application.dataset_preparation import (
    prepare_application_dataset,
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.scheduling.models import (
    FixedActiveSessionsConfig,
    RequestRateConfig,
    ZeroThinkTimeConfig,
)
from perf_benchmark.core.errors import SupplyCalibrationError
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.calibration import calibrate_supply
from perf_benchmark.datasets.pipeline.media import MediaLimits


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
                        "token_name": "test-user",
                        "created": f"2026-08-07T00:00:{index % 60:02d}Z",
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                        "messages": [{"role": "user", "content": content}],
                    }
                )
                + "\n"
            )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )
    workload = RequestRateConfig(request_rate=100, max_in_flight_requests=1)
    binding = resolve_dataset_profile_binding(dataset)
    prepared = prepare_application_dataset(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    )
    selection_service = configured_selection_assembly(
        tmp_path / "selection", SelectionConfigModel(), media_limits=MediaLimits()
    )
    return selection_service.materialize(
        prepared, selection_service.select(prepared, run_id="calibration")
    )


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
                        "token_name": "test-user",
                        "created": f"2026-08-07T00:00:{index % 60:02d}Z",
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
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
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "media-prepared",
    )
    workload = RequestRateConfig(request_rate=1_000, max_in_flight_requests=1)
    binding = resolve_dataset_profile_binding(dataset)
    prepared = prepare_application_dataset(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    )
    selection_service = configured_selection_assembly(
        tmp_path / "media-selection",
        SelectionConfigModel(),
        protocol_capabilities={
            "input_kinds": ("chat",),
            "media": {
                "kinds": ("image",),
                "placements": ("message-content",),
                "mixed_kinds": False,
            },
        },
        media_limits=MediaLimits(),
    )
    return selection_service.materialize(
        prepared, selection_service.select(prepared, run_id="media-calibration")
    )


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
                                "token_name": f"user-{session}",
                                "created": f"2026-08-07T00:00:{turn:02d}Z",
                                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                                "conversation_id": f"session-{session}",
                                "sequence": turn,
                            "messages": [{"role": "user", "content": content}],
                        }
                    )
                    + "\n"
                )
    from perf_benchmark.config import ConversationKeyPartitionConfig

    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        conversation_partition=ConversationKeyPartitionConfig(),
        work_dir=tmp_path / "turn-prepared",
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time=ZeroThinkTimeConfig(),
    )
    binding = resolve_dataset_profile_binding(dataset)
    prepared = prepare_application_dataset(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    )
    selection_service = configured_selection_assembly(
        tmp_path / "turn-selection", SelectionConfigModel(), media_limits=MediaLimits()
    )
    return selection_service.materialize(
        prepared, selection_service.select(prepared, run_id="turn-calibration")
    )


@pytest.mark.asyncio
async def test_supply_calibration_qualifies_full_text_path_within_ten_seconds(
    tmp_path: Path,
) -> None:
    result = await calibrate_supply(
        _selection(tmp_path, 256),
        FeedPlan(max_units=64, max_bytes=1024 * 1024),
        RequestRateConfig(request_rate=1_000, max_in_flight_requests=1),
    )

    assert result.passed is True
    assert result.duration_s < 10
    assert result.row_headroom >= 2
    assert result.byte_headroom >= 2
    assert result.rows_per_s > 0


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
            RequestRateConfig(request_rate=1_000, max_in_flight_requests=1),
            1,
            1,
        ),
        (
            "128-kib-text",
            _selection(tmp_path / "text-128k", 16, 128 * 1024),
            FeedPlan(max_units=4, max_bytes=1024 * 1024),
            RequestRateConfig(request_rate=1_000, max_in_flight_requests=1),
            1,
            1,
        ),
        (
            "2-mib-multimodal",
            _media_selection(tmp_path / "media", 4, 2 * 1024 * 1024),
            FeedPlan(max_units=2, max_bytes=8 * 1024 * 1024),
            RequestRateConfig(request_rate=100, max_in_flight_requests=1),
            1,
            1,
        ),
        (
            "16-kib-dynamic-turns",
            _turn_selection(tmp_path / "turns", 32, 4, 16 * 1024),
            FeedPlan(max_units=8, max_bytes=1024 * 1024),
            RequestRateConfig(request_rate=1_000, max_in_flight_requests=1),
            1,
            1,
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
