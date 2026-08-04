from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.core.models import ChatInput
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.datasets.adapters.openai_audio import OpenAIAudioNormalizer
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.adapters.openai_vectors import OpenAIRerankNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.synthetic_reader import SyntheticTokenReader
from perf_benchmark.protocols.openai_chat import OpenAIChatEncoder, OpenAIChatTarget


def _source(tmp_path: Path, kind: str, **config) -> Path:
    source = tmp_path / f"synthetic-{kind}.json"
    source.write_text(
        json.dumps(
            {
                "kind": kind,
                "count": 3,
                "seed": 2024,
                "asset_dir": str(tmp_path / "assets" / kind),
                **config,
            }
        ),
        encoding="utf-8",
    )
    return source


def test_synthetic_rerank_rows_follow_existing_normalizer_contract(
    tmp_path: Path,
) -> None:
    rows = list(
        SyntheticTokenReader().read(
            _source(
                tmp_path,
                "rerank",
                documents={"min": 2, "max": 4},
                text_chars=32,
            )
        )
    )

    normalized = [OpenAIRerankNormalizer().normalize(row) for row in rows]
    assert len(normalized) == 3
    assert all(2 <= len(item.input.documents) <= 4 for item in normalized)
    assert all(len(item.input.query) == 32 for item in normalized)


def test_synthetic_images_stay_as_file_references_until_encoding(
    tmp_path: Path,
) -> None:
    row = next(
        SyntheticTokenReader().read(_source(tmp_path, "image", image={"width": 8, "height": 6}))
    )
    image_item = row.value["messages"][0]["content"][1]
    image_path = Path(image_item["image_url"]["url"])

    assert image_path.is_file()
    assert image_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    normalized = OpenAIMessagesNormalizer().normalize(row)
    assert isinstance(normalized.input, ChatInput)
    assert str(image_path) in str(normalized.input.messages[0].content)
    request = OpenAIChatEncoder().encode(
        RequestSpec(
            run_id="run",
            trial_id="trial",
            request_id="request",
            attempt_id="attempt",
            source_request_id="source",
            session_id=None,
            turn_id=None,
            input=normalized.input,
            max_output_tokens=8,
        ),
        OpenAIChatTarget(base_url="http://localhost", model="m"),
    )
    url = request.json_body["messages"][0]["content"][1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert str(image_path) not in url


def test_synthetic_audio_writes_bounded_wav_file_references(tmp_path: Path) -> None:
    rows = list(
        SyntheticTokenReader().read(
            _source(
                tmp_path,
                "audio",
                audio={"duration_ms": 25, "sample_rate": 8000},
            )
        )
    )

    normalized = [OpenAIAudioNormalizer().normalize(row) for row in rows]
    assert len(normalized) == 3
    for item in normalized:
        path = Path(item.input.content_ref)
        assert path.is_file()
        assert path.read_bytes().startswith(b"RIFF")
        assert path.stat().st_size < 1024


def test_prepared_cache_hit_restores_missing_synthetic_assets(tmp_path: Path) -> None:
    source = _source(tmp_path, "image", image={"width": 4, "height": 4})
    pipeline = DatasetPipeline(
        SyntheticTokenReader(),
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    )
    config = DatasetPrepareConfig(work_dir=tmp_path / "work")

    first = pipeline.prepare(source, config)
    image = tmp_path / "assets" / "image" / "image-00000000.png"
    image.unlink()
    second = pipeline.prepare(source, config)

    assert second.snapshot_id == first.snapshot_id
    assert second.manifest.diagnostics.cache_status == "hit"
    assert image.is_file()
