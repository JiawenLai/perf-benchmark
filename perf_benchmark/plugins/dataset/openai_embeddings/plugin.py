"""openai-embeddings Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.core.models import EmbeddingInput
from perf_benchmark.corpus import InputKind, Sample
from perf_benchmark.corpus.normalization import InputBatch
from perf_benchmark.plugins.dataset.contract import IndependentDatasetPlugin
from perf_benchmark.plugins.dataset.independent_support import canonical_record, source_row


class OpenAIEmbeddingsDatasetPlugin(IndependentDatasetPlugin):
    plugin = "openai-embeddings-dataset"
    input_kind = InputKind.EMBEDDING

    def normalize_row(
        self, batch: InputBatch, index: int
    ) -> Sample:
        source_ref, row, body = source_row(batch, index)
        value = body.get("input")
        if isinstance(value, str) and value:
            texts = (value,)
        elif (
            isinstance(value, list)
            and value
            and all(isinstance(item, str) and item for item in value)
        ):
            texts = tuple(value)
        else:
            raise ValueError(f"{source_ref}: embedding input must be text or text list")
        return canonical_record(
            batch,
            index,
            row,
            EmbeddingInput(texts),
            InputKind.EMBEDDING,
        )


PLUGIN = OpenAIEmbeddingsDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "OpenAIEmbeddingsDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "register",
]
