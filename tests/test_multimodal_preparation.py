from __future__ import annotations

import asyncio
import base64
import json
import threading
import wave
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.components import build_component_graph
from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    SelectionConfigModel,
    TargetConfig,
)
from perf_benchmark.core.models import FeedPlan, MediaReference, TextPart
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.openai_chat import OpenAIChatEncoder, OpenAIChatTarget


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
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


async def _first_request(prepared, work_dir: Path):
    selection = configured_selection_assembly(
        work_dir, SelectionConfigModel()
    ).apply(prepared, run_id="media")
    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=1, max_bytes=1024 * 1024))
    try:
        return (await feed.fetch_units_async())[0].request
    finally:
        await feed.close()


def test_prepare_localizes_ordered_image_audio_and_video_parts(tmp_path: Path) -> None:
    image = tmp_path / "source.png"
    audio = tmp_path / "source.wav"
    video = tmp_path / "source.mp4"
    image.write_bytes(_PNG)
    _write_audio(audio)
    video.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 16)
    source = tmp_path / "requests.jsonl"
    source.write_text(
        json.dumps(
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
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "prepared",
        cache_policy="run-scoped",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        media_store = Path(prepared.media_store_uri)
        assert media_store.is_dir()
        assert prepared.manifest.diagnostics.media_count == 3
        assert prepared.manifest.diagnostics.media_kinds == ("audio", "image", "video")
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
        assert all(Path(item.uri).is_file() for item in references)

    assert not media_store.exists()


def test_http_media_is_prepared_before_feed_and_request_encoding(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "prepared",
        cache_policy="run-scoped",
    )
    with _remote_png() as remote_url:
        source.write_text(
            json.dumps(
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
        scope = PreparedDatasetScope.acquire(
            dataset, FixedConcurrencyConfig(concurrency=1)
        )

    with scope as prepared:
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


def test_missing_or_over_limit_media_fails_preparation_atomically(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        json.dumps(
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
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "prepared",
        media_max_item_bytes=8,
        media_max_aggregate_bytes=8,
    )

    with pytest.raises(ValueError, match="media file does not exist"):
        PreparedDatasetScope.acquire(dataset, FixedConcurrencyConfig(concurrency=1))

    assert not list(dataset.work_dir.glob("prepared-*"))
    assert not list(dataset.work_dir.glob(".*-building-*"))


def test_prepare_resolves_relative_media_against_recursive_source_file(tmp_path: Path) -> None:
    source = tmp_path / "dataset"
    shard = source / "main"
    shard.mkdir(parents=True)
    (shard / "image.png").write_bytes(_PNG)
    (shard / "request.json").write_text(
        json.dumps(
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
        format="json",
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "prepared",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        request = asyncio.run(_first_request(prepared, tmp_path / "selection"))
        reference = request.input.messages[0].content[0]
        assert reference.payload == _PNG


def test_protocol_media_capability_rejects_video_before_target_io(tmp_path: Path) -> None:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 16)
    source = tmp_path / "requests.jsonl"
    source.write_text(
        json.dumps(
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
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://target-must-not-be-called",
            protocol={"kind": "openai-chat"},
        ),
        dataset=DatasetConfig(
            path=source,
            normalizer={"kind": "openai-messages"},
            work_dir=tmp_path / "prepared",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    graph = build_component_graph(config)

    with pytest.raises(ValueError, match="does not support media kinds.*video"):
        PreparedDatasetScope.acquire(
            config.dataset,
            config.workload,
            component_graph=graph,
        )

    assert not list(config.dataset.work_dir.glob("prepared-*"))
