from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
import wave
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.application.preparation.selection_assembly import (
    SelectionAssemblyService,
    configured_selection_assembly,
    release_prepared_workloads,
)
from perf_benchmark.config import DatasetConfig
from perf_benchmark.core.models import ContextMode, FeedPlan, MediaReference, TextPart
from perf_benchmark.core.errors import InputStarvationError
from perf_benchmark.datasets.preparation.media import MediaLimits
from perf_benchmark.datasets.preparation.media import PreparedMediaStore
from perf_benchmark.datasets.preparation import media as media_pipeline
from perf_benchmark.application.preparation.workload_feed import ParquetWorkloadFeed
from perf_benchmark.datasets.preparation.prepared_workload import PreparedWorkloadArtifact
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.scheduling.specs import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    ZeroThinkTimeConfig,
)
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.plugins.protocol.openai_chat.runtime import OpenAIChatEncoder, OpenAIChatTarget
from perf_benchmark.plugins.protocol.openai_responses.runtime import (
    OpenAIResponsesEncoder,
    OpenAIResponsesTarget,
)
from perf_benchmark.plugins.host.catalog import frozen_catalog
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_MEDIA_CAPABILITIES = {
    "kinds": ("image", "audio", "video"),
    "placements": ("message-content", "model-input"),
    "mixed_kinds": True,
}


def _protocol_capabilities(plugin: str):
    catalog = frozen_catalog()
    activation = catalog.activate(
        {"name": "protocol", "plugin": f"{plugin}", "config": {"base_url": "http://target"}},
        expected_scope="run",
    )
    return catalog.create_provider(
        activation, "protocol", DefinitionCompileContext(Path("facts.sqlite"))
    ).capabilities


def _acquire(dataset, workload):
    binding = resolve_dataset_profile_binding(dataset)
    return PreparedDatasetScope.acquire(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    )


def _dump(row: dict[str, object]) -> str:
    return json.dumps(
        {
            **row,
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "token_name": "media-user",
            "created": "2026-01-01T00:00:00Z",
        }
    )


def _write_audio(path: Path) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\0\0" * 8)


@contextmanager
def _remote_png():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/image.png":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_PNG)))
            self.end_headers()
            self.wfile.write(_PNG)

        def log_message(self, _format: str, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/image.png"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


async def _first_request(
    prepared,
    work_dir: Path,
    plan: FeedPlan | None = None,
    selection_config: SelectionConfigModel | None = None,
):
    selection_service = configured_selection_assembly(
        work_dir,
        selection_config or SelectionConfigModel(),
        required_units=1,
        media_limits=MediaLimits(),
        protocol_capabilities={
            "input_kinds": ("chat", "audio"),
            "media": _MEDIA_CAPABILITIES,
        },
    )
    selection = selection_service.materialize(
        prepared, selection_service.select(prepared, run_id="media")
    )
    feed = ParquetWorkloadFeed(
        selection.prepared_workload,
        plan or FeedPlan(max_units=1, max_bytes=1024 * 1024),
    )
    try:
        return (await feed.fetch_units_async())[0].request
    finally:
        await feed.close()


def test_selected_materialization_applies_effective_media_limits_before_feed(
    tmp_path: Path,
) -> None:
    image = tmp_path / "source.png"
    image.write_bytes(_PNG)
    source = tmp_path / "requests.jsonl"
    source.write_text(
        _dump(
            {
                "id": "limited",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": str(image)}}
                        ],
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )

    with _acquire(dataset, FixedConcurrencyConfig(concurrency=1)) as prepared:
        selection_service = configured_selection_assembly(
            tmp_path / "selection",
            SelectionConfigModel(),
            required_units=1,
            media_limits=MediaLimits(
                max_item_bytes=len(_PNG) - 1,
                max_aggregate_bytes=len(_PNG) * 2,
                max_items=2,
                max_items_per_request=1,
            ),
            protocol_capabilities={
                "input_kinds": ("chat",),
                "media": {
                    "kinds": ("image",),
                    "placements": ("message-content",),
                    "mixed_kinds": False,
                },
            },
        )
        pool = selection_service.select(prepared, run_id="limited")
        with pytest.raises(ValueError, match="media item exceeds limit"):
            selection_service.materialize(prepared, pool)

    assert not list((tmp_path / "selection").glob(".prepared-media-*"))


def test_incompatible_selected_media_fails_before_resource_acquisition(
    tmp_path: Path,
) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        _dump(
            {
                "id": "unsupported",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": "must-not-be-opened.png"},
                            }
                        ],
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )

    with _acquire(dataset, FixedConcurrencyConfig(concurrency=1)) as prepared:
        selection_service = configured_selection_assembly(
            tmp_path / "selection",
            SelectionConfigModel(),
            required_units=1,
            media_limits=MediaLimits(),
            protocol_capabilities={
                "input_kinds": ("chat",),
                "media": {
                    "kinds": (),
                    "placements": (),
                    "mixed_kinds": False,
                },
            },
        )
        pool = selection_service.select(prepared, run_id="unsupported")
        with pytest.raises(ValueError, match="does not support media kinds") as captured:
            selection_service.materialize(prepared, pool)

    assert "media file does not exist" not in str(captured.value)


def test_selected_tool_choice_is_rejected_before_responses_workload_publication(
    tmp_path: Path,
) -> None:
    source = tmp_path / "tool-choice.jsonl"
    source.write_text(
        _dump(
            {
                "id": "unsupported-tool-choice",
                "messages": [{"role": "user", "content": "use the lookup tool"}],
                "tools": [{"type": "function", "function": {"name": "lookup"}}],
                "tool_choice": {
                    "type": "function",
                    "function": {"name": "lookup"},
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared-tool-choice",
    )
    selection_dir = tmp_path / "selection-tool-choice"

    with _acquire(dataset, FixedConcurrencyConfig(concurrency=1)) as prepared:
        service = SelectionAssemblyService(
            selection_dir,
            SelectionConfigModel(),
            required_units=1,
            protocol="openai-responses",
            protocol_capabilities=_protocol_capabilities("openai-responses"),
            protocol_semantic_validator=OpenAIResponsesEncoder.validate_input,
            media_limits=MediaLimits(),
            context_mode=ContextMode.RECORDED_SNAPSHOT,
        )
        pool = service.select(prepared, run_id="unsupported-tool-choice")
        with pytest.raises(ValueError, match="tool_choice"):
            service.materialize(prepared, pool)

    assert not list(selection_dir.glob("prepared-workload-*"))
    assert not list(selection_dir.glob(".prepared-workload-*"))


@pytest.mark.parametrize(
    ("message", "expected"),
    (
        (
            {
                "role": "assistant",
                "content": "calling",
                "tool_calls": [
                    {"id": "call-1", "function": {"name": "lookup", "arguments": "{}"}}
                ],
            },
            "tool_calls",
        ),
        (
            {"role": "tool", "content": "result", "tool_call_id": "call-1"},
            "tool_results",
        ),
    ),
)
def test_selected_tool_semantics_fail_at_materialization_boundary(
    tmp_path: Path, message: dict[str, object], expected: str
) -> None:
    source = tmp_path / "tool-semantics.jsonl"
    source.write_text(
        _dump(
            {
                "id": "unsupported-tool-semantics",
                "messages": [message],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared-tool-semantics",
    )
    selection_dir = tmp_path / "selection-tool-semantics"
    with _acquire(dataset, FixedConcurrencyConfig(concurrency=1)) as prepared:
        service = SelectionAssemblyService(
            selection_dir,
            SelectionConfigModel(),
            required_units=1,
            protocol="openai-responses",
            protocol_capabilities=_protocol_capabilities("openai-responses"),
            protocol_semantic_validator=OpenAIResponsesEncoder.validate_input,
            media_limits=MediaLimits(),
            context_mode=ContextMode.RECORDED_SNAPSHOT,
        )
        pool = service.select(prepared, run_id="unsupported-tool-semantics")
        with pytest.raises(ValueError, match=expected) as captured:
            service.materialize(prepared, pool)
    assert captured.value.context == {
        "sequence_id": "unsupported-tool-semantics",
        "turn_ordinal": 0,
        "capability_code": "openai-responses:request-semantics",
    }
    assert not list(selection_dir.glob("prepared-workload-*"))


def test_selected_request_controls_fail_at_materialization_boundary(tmp_path: Path) -> None:
    source = tmp_path / "request-controls.jsonl"
    source.write_text(
        _dump(
            {
                "id": "unsupported-request-controls",
                "token_name": "controls-session",
                "created": "2026-01-01T00:00:00Z",
                "messages": [{"role": "user", "content": "hello"}],
                "temperature": 0.2,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="swe",
        work_dir=tmp_path / "prepared-request-controls",
    )
    selection_dir = tmp_path / "selection-request-controls"
    with _acquire(
        dataset,
        FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time=ZeroThinkTimeConfig(),
        ),
    ) as prepared:
        service = SelectionAssemblyService(
            selection_dir,
            SelectionConfigModel(),
            required_units=1,
            protocol="openai-chat",
            protocol_capabilities=_protocol_capabilities("openai-chat"),
            media_limits=MediaLimits(),
            context_mode=ContextMode.RECORDED_SNAPSHOT,
        )
        pool = service.select(prepared, run_id="unsupported-request-controls")
        with pytest.raises(ValueError, match="request controls") as captured:
            service.materialize(prepared, pool)
    assert captured.value.context["sequence_id"]
    assert captured.value.context["turn_ordinal"] == 0
    assert captured.value.context["capability_code"] == "openai-chat:request-controls"
    assert not list(selection_dir.glob("prepared-workload-*"))


def test_duplicate_media_references_count_once_toward_prepared_workload_bytes(
    tmp_path: Path,
) -> None:
    image = tmp_path / "source.png"
    image.write_bytes(_PNG)
    source = tmp_path / "requests.jsonl"
    media_part = {"type": "image_url", "image_url": {"url": str(image)}}
    source.write_text(
        _dump(
            {
                "id": "duplicates",
                "messages": [
                    {"role": "user", "content": [media_part, media_part]}
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )

    with _acquire(dataset, FixedConcurrencyConfig(concurrency=1)) as prepared:
        service = configured_selection_assembly(
            tmp_path / "selection",
            SelectionConfigModel(),
            required_units=1,
            media_limits=MediaLimits(
                max_item_bytes=len(_PNG),
                max_aggregate_bytes=len(_PNG) + 1,
                max_items=2,
                max_items_per_request=2,
            ),
            protocol_capabilities={
                "input_kinds": ("chat",),
                "media": _MEDIA_CAPABILITIES,
            },
        )
        pool = service.select(prepared, run_id="duplicates")
        selection = service.materialize(prepared, pool)
        metadata = json.loads(
            (Path(selection.prepared_workload.store_uri) / PreparedWorkloadArtifact.METADATA_NAME)
            .read_text(encoding="utf-8")
        )
        assert metadata["media"]["total_bytes"] == len(_PNG)
        assert metadata["media"]["unique_count"] == 1


def test_data_uri_rejects_oversize_before_base64_decode(tmp_path: Path, monkeypatch) -> None:
    store = PreparedMediaStore(
        tmp_path / "building",
        tmp_path / "published",
        MediaLimits(max_item_bytes=3, max_aggregate_bytes=3),
        capabilities=_MEDIA_CAPABILITIES,
    )
    reference = MediaReference("image", "data:image/png;base64," + "A" * 400)

    def fail_decode(*_args, **_kwargs):
        raise AssertionError("oversize data URI was decoded")

    monkeypatch.setattr(media_pipeline.base64, "b64decode", fail_decode)
    with pytest.raises(ValueError, match="before decoding"):
        store.localize(reference, "requests.jsonl:1")


def test_selected_materialization_localizes_ordered_media_parts(tmp_path: Path) -> None:
    image = tmp_path / "source.png"
    audio = tmp_path / "source.wav"
    video = tmp_path / "source.mp4"
    image.write_bytes(_PNG)
    _write_audio(audio)
    video.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 16)
    source = tmp_path / "requests.jsonl"
    source.write_text(
        _dump(
            {
                "id": "mixed",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "inspect"},
                            {"type": "image_url", "image_url": {"url": str(image)}},
                            {"type": "audio_url", "audio_url": {"url": str(audio)}},
                            {"type": "video_url", "video_url": {"url": str(video)}},
                        ],
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
        cache_policy="run-scoped",
    )

    with _acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.media_store_uri is None
        request = asyncio.run(_first_request(prepared, tmp_path / "selection"))
        parts = request.input.messages[0].content
        assert isinstance(parts[0], TextPart)
        references = parts[1:]
        assert [item.kind for item in references] == ["image", "audio", "video"]
        assert all(isinstance(item, MediaReference) for item in references)
        assert all(Path(item.uri).is_file() for item in references)
        assert all(item.sha256 and item.size_bytes for item in references)
        encoded = OpenAIChatEncoder().encode(
            RequestSpec(
                "run", "trial", "request", "attempt", "source", None, None,
                request.input, 8,
            ),
            OpenAIChatTarget("http://localhost", "model"),
        )
        wire_parts = encoded.json_body["messages"][0]["content"]
        assert [item["type"] for item in wire_parts] == [
            "text", "image_url", "input_audio", "video_url"
        ]
        assert wire_parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
        assert base64.b64decode(wire_parts[2]["input_audio"]["data"]) == audio.read_bytes()
        assert wire_parts[3]["video_url"]["url"].startswith("data:video/mp4;base64,")
        image.unlink()
        audio.unlink()
        video.unlink()
        assert all(item.payload for item in references)



def test_http_media_is_loaded_only_for_selected_request(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
        cache_policy="run-scoped",
    )
    with _remote_png() as remote_url:
        source.write_text(
            _dump(
                {
                    "id": "remote-image",
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": remote_url}}
                            ],
                        }
                    ],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        with _acquire(
            dataset, FixedConcurrencyConfig(concurrency=1)
        ) as prepared:
            request = asyncio.run(_first_request(prepared, tmp_path / "selection-http"))
            reference = request.input.messages[0].content[0]
            assert reference.payload == _PNG
            assert reference.source_uri == remote_url
            encoded = OpenAIChatEncoder().encode(
                RequestSpec(
                    "run", "trial", "request", "attempt", "source", None, None,
                    request.input, 8,
                ),
                OpenAIChatTarget("http://localhost", "model"),
            )
            assert encoded.json_body["messages"][0]["content"][0]["image_url"][
                "url"
            ].startswith("data:image/png;base64,")


def test_unselected_missing_media_is_never_acquired(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        "\n".join(
            (
                _dump({"id": "selected", "messages": [{"role": "user", "content": "ok"}]}),
                _dump(
                    {
                        "id": "unselected",
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": "does-not-exist.png"},
                                    }
                                ],
                            }
                        ],
                    }
                ),
            )
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared-unselected",
    )

    with _acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        request = asyncio.run(
            _first_request(
                prepared,
                tmp_path / "selected-only",
                    selection_config=SelectionConfigModel(),
            )
        )

    assert request.source_request_id == "selected"


def test_session_feed_localizes_only_selected_media_and_cleans_up(tmp_path: Path) -> None:
    image = tmp_path / "source.png"
    image.write_bytes(_PNG)
    source = tmp_path / "sessions.jsonl"
    rows = (
        {
            "id": "selected-0",
            "conversation_id": "selected",
            "sequence": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": str(image)}}
                    ],
                }
            ],
        },
        {
            "id": "selected-1",
            "conversation_id": "selected",
            "sequence": 1,
            "messages": [{"role": "user", "content": "continue"}],
        },
        {
            "id": "selected-safe-0",
            "conversation_id": "selected-safe",
            "sequence": 0,
            "messages": [{"role": "user", "content": "safe"}],
        },
        {
            "id": "unselected-0",
            "conversation_id": "unselected",
            "sequence": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "must-not-be-opened.png"},
                        }
                    ],
                }
            ],
        },
    )
    source.write_text("\n".join(_dump(row) for row in rows) + "\n", encoding="utf-8")
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared-sessions",
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=1,
        think_time=ZeroThinkTimeConfig(),
    )

    with _acquire(dataset, workload) as prepared:
        service = configured_selection_assembly(
            tmp_path / "session-selection",
            SelectionConfigModel(),
            required_units=2,
            media_limits=MediaLimits(),
            protocol_capabilities={
                "input_kinds": ("chat",),
                "media": _MEDIA_CAPABILITIES,
            },
        )
        selection = service.materialize(
            prepared, service.select(prepared, run_id="session-media")
        )
        workload_path = Path(selection.prepared_workload.store_uri)
        async def consume_session():
            class SlowSessionFeed(ParquetWorkloadFeed):
                def _next_unit(self):
                    if getattr(self, "_session_feed_reads", 0):
                        time.sleep(0.1)
                    self._session_feed_reads = getattr(self, "_session_feed_reads", 0) + 1
                    return super()._next_unit()

            feed = SlowSessionFeed(
                selection.prepared_workload,
                FeedPlan(max_units=1, max_bytes=1024 * 1024),
            )
            try:
                await feed.prime()
                feed.enforce_no_starvation()
                session = (await feed.fetch_units_async())[0]
                assert session.turns == ()
                turn = await feed.fetch_turn_async(session.turn_offset, 0)
                with pytest.raises(InputStarvationError, match="Input Starvation"):
                    await feed.fetch_units_async()
                return turn, feed.diagnostics
            finally:
                await feed.close()

        turn, diagnostics = asyncio.run(consume_session())
        reference = turn.request.input.messages[0].content[0]
        assert reference.payload == _PNG
        assert diagnostics.prefetch_units_high_water == 1
        assert diagnostics.prefetch_mb_high_water > 0
        assert diagnostics.feed_starvation_count == 1
        assert release_prepared_workloads(selection) == ()
        assert not workload_path.exists()


def test_missing_or_over_limit_media_fails_selected_materialization(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        _dump(
            {
                "id": "missing",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": "missing.png"}}
                        ],
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
        media_max_item_bytes=8,
        media_max_aggregate_bytes=8,
    )

    with _acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        with pytest.raises(ValueError, match="media file does not exist"):
            asyncio.run(
                _first_request(
                    prepared,
                    tmp_path / "missing-selection",
                    FeedPlan(
                        max_units=1,
                        max_bytes=1024 * 1024,
                    ),
                )
            )


def test_prepare_resolves_relative_media_against_recursive_source_file(tmp_path: Path) -> None:
    source = tmp_path / "dataset"
    shard = source / "main"
    shard.mkdir(parents=True)
    (shard / "image.png").write_bytes(_PNG)
    (shard / "request.json").write_text(
        _dump(
            {
                "id": "relative",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": "image.png"}}
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )

    with _acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        request = asyncio.run(_first_request(prepared, tmp_path / "selection"))
        reference = request.input.messages[0].content[0]
        assert reference.payload == _PNG


def test_protocol_encoder_rejects_incompatible_selected_media(tmp_path: Path) -> None:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 16)
    source = tmp_path / "requests.jsonl"
    source.write_text(
        _dump(
            {
                "id": "video",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "video_url", "video_url": {"url": str(video)}}
                        ],
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )
    with _acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        request = asyncio.run(_first_request(prepared, tmp_path / "video-selection"))
        with pytest.raises(ValueError, match="supports text and prepared image"):
            OpenAIResponsesEncoder().encode(
                RequestSpec(
                    "run", "trial", "request", "attempt", "source", None, None,
                    request.input, 8,
                ),
                OpenAIResponsesTarget("http://target-must-not-be-called", "model"),
            )
