"""openai-audio Dataset Plugin."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from perf_benchmark.core.models import AudioInput
from perf_benchmark.corpus import (
    InputKind,
    Sample,
    MediaLocator,
)
from perf_benchmark.corpus.normalization import InputBatch
from perf_benchmark.plugins.dataset.contract import IndependentDatasetPlugin
from perf_benchmark.plugins.dataset.independent_support import (
    canonical_record,
    optional_non_negative_int,
    resolve_media_uri,
    source_row,
)


class OpenAIAudioDatasetPlugin(IndependentDatasetPlugin):
    profile = "openai-audio"
    input_kind = InputKind.AUDIO
    media_kinds = ("audio",)

    def normalize_row(
        self, batch: InputBatch, index: int
    ) -> Sample:
        source_ref, row, body = source_row(batch, index)
        locator = body.get("audio_path")
        if not isinstance(locator, str) or not locator:
            raise ValueError(f"{source_ref}: audio_path must be non-empty text")
        audio_format = body.get("format") or Path(urlsplit(locator).path).suffix.lstrip(".")
        if not isinstance(audio_format, str) or not audio_format:
            raise ValueError(f"{source_ref}: audio format must be non-empty text")
        mime_type = f"audio/{audio_format.lower().lstrip('.')}"
        media = MediaLocator(
            "audio",
            resolve_media_uri(locator, source_ref),
            mime_type=mime_type,
        )
        return canonical_record(
            batch,
            index,
            row,
            AudioInput(media),
            InputKind.AUDIO,
            requested_output_limit=optional_non_negative_int(
                body.get("max_tokens"), source_ref
            ),
        )


PLUGIN = OpenAIAudioDatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "OpenAIAudioDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
