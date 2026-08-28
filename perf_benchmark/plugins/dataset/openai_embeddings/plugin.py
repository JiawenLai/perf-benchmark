"""openai-embeddings Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.core.models import EmbeddingInput
from perf_benchmark.datasets.preparation import CanonicalInputKind, CanonicalWorkloadRecord
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch
from perf_benchmark.plugins.dataset.contract import IndependentDatasetPlugin
from perf_benchmark.plugins.dataset.independent_support import canonical_record, source_row


class OpenAIEmbeddingsDatasetPlugin(IndependentDatasetPlugin):
    profile = "openai-embeddings"
    input_kind = CanonicalInputKind.EMBEDDING

    def normalize_row(
        self, batch: ProfileInputBatch, index: int
    ) -> CanonicalWorkloadRecord:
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
            CanonicalInputKind.EMBEDDING,
        )


PLUGIN = OpenAIEmbeddingsDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "OpenAIEmbeddingsDatasetPlugin",
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
