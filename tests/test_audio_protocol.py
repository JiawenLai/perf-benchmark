from __future__ import annotations

from support import dataset_plugin

from support import configured_benchmark

from contextlib import asynccontextmanager
import hashlib
import json
import sqlite3
import wave
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.models import AudioInput, ChatInput, MediaReference, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.corpus import MediaLocator
from perf_benchmark.protocols.http import HttpResponseChunk, MultipartFile
from perf_benchmark.plugins.protocol.openai_audio.runtime import (
    OpenAIAudioDecoder,
    OpenAIAudioEncoder,
    OpenAIAudioTarget,
)
from perf_benchmark.plugins.protocol.openai_chat.runtime import (
    FirstOutputReceived,
    ResponseCompleted,
    TextDelta,
)


def _spec(model_input, *, max_output_tokens: int | None = 32) -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id="request",
        attempt_id="attempt",
        source_request_id="source",
        session_id=None,
        turn_id=None,
        input=model_input,
        max_output_tokens=max_output_tokens,
    )


def _wav_bytes(path: Path) -> bytes:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\0\0" * 8)
    return path.read_bytes()


def test_audio_encoder_uses_prefetched_payload_without_file_io(tmp_path: Path) -> None:
    payload = _wav_bytes(tmp_path / "sample.wav")
    digest = hashlib.sha256(payload).hexdigest()

    request = OpenAIAudioEncoder().encode(
        _spec(
            AudioInput(
                MediaReference(
                    "audio",
                    "/already-removed.wav",
                    "audio/wav",
                    digest,
                    len(payload),
                    payload=payload,
                )
            )
        ),
        OpenAIAudioTarget(
            base_url="http://localhost:8000/",
            model="whisper",
            api_key="secret",
            extra_body={"language": "en"},
        ),
    )

    assert request.url == "http://localhost:8000/v1/audio/transcriptions"
    assert request.json_body is None
    assert request.headers == {}
    assert request.multipart_body is not None
    assert request.multipart_body.fields == {
        "model": "whisper",
        "stream": "true",
        "stream_include_usage": "true",
        "max_tokens": "32",
        "language": "en",
    }
    assert request.multipart_body.files == (
        MultipartFile("file", None, f"{digest}.wav", "audio/wav", payload),
    )

    with pytest.raises(TypeError, match="AudioInput"):
        OpenAIAudioEncoder().encode(
            _spec(ChatInput((Message("user", "hello"),))),
            OpenAIAudioTarget(base_url="http://localhost", model="whisper"),
        )

    with pytest.raises(TypeError, match="materialized Media Reference"):
        OpenAIAudioEncoder().encode(
            _spec(AudioInput(MediaLocator("audio", "source.wav", "audio/wav"))),
            OpenAIAudioTarget(base_url="http://localhost", model="whisper"),
        )


def test_audio_decoder_accepts_non_stream_transcription() -> None:
    decoder = OpenAIAudioDecoder(stream=False)
    decoder.feed(HttpResponseChunk(b'{"text":"transcript"}', 10))

    assert decoder.finish(20) == [
        FirstOutputReceived(20),
        TextDelta("transcript", 20),
        ResponseCompleted(20),
    ]


@asynccontextmanager
async def _audio_server(captured: dict):
    async def handler(request: web.Request):
        reader = await request.multipart()
        fields: dict[str, str] = {}
        async for part in reader:
            if part.name == "file":
                captured["filename"] = part.filename
                captured["content_type"] = part.headers["Content-Type"]
                captured["audio"] = await part.read()
            else:
                fields[str(part.name)] = await part.text()
        captured["fields"] = fields

        response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"transcript"}}]}\n\n')
        await response.write(
            b'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post("/audio", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_audio_runs_from_dataset_file_reference(tmp_path: Path, write_jsonl) -> None:
    audio = tmp_path / "sample.wav"
    payload = _wav_bytes(audio)
    digest = hashlib.sha256(payload).hexdigest()
    source = write_jsonl(
        "audio.jsonl",
        [{"id": "audio-one", "audio_path": str(audio), "format": "wav"}],
    )
    captured: dict = {}

    async with _audio_server(captured) as base_url:
        result = await run_benchmark(
            configured_benchmark(
                target=TargetConfig(
                    base_url=base_url,
                    model="whisper",
                    protocol={
                        "kind": "openai-audio",
                        "endpoint": "/audio",
                        "stream": True,
                    },
                ),
                dataset=dataset_plugin('openai-audio-dataset', 
                    path=source,
                                        work_dir=tmp_path / "work",
                ),
                trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(
                    database=tmp_path / "results.db",
                    reporters=(),
                ),
            )
        )

    assert result.summary.offered == result.summary.succeeded == 1
    assert captured == {
        "filename": f"{digest}.wav",
        "content_type": "audio/wav",
        "audio": payload,
        "fields": {
            "model": "whisper",
            "stream": "true",
            "stream_include_usage": "true",
        },
    }
    with sqlite3.connect(tmp_path / "results.db") as connection:
        scheduling = json.loads(
            connection.execute(
                "SELECT policy_json FROM scheduling_facts WHERE execution='measured'"
            ).fetchone()[0]
        )
        trial_diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )
    assert scheduling["data_supply_calibration"]["passed"] is True
    assert trial_diagnostics["calibration_passed"] is True
    assert trial_diagnostics["feed_starvation_count"] == 0
