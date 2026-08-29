"""openai-rerank Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.core.models import RerankInput
from perf_benchmark.corpus import InputKind, Sample
from perf_benchmark.corpus.normalization import InputBatch
from perf_benchmark.plugins.dataset.contract import IndependentDatasetPlugin
from perf_benchmark.plugins.dataset.independent_support import canonical_record, source_row


class OpenAIRerankDatasetPlugin(IndependentDatasetPlugin):
    profile = "openai-rerank"
    input_kind = InputKind.RERANK

    def normalize_row(
        self, batch: InputBatch, index: int
    ) -> Sample:
        source_ref, row, body = source_row(batch, index)
        query = body.get("query")
        documents = body.get("documents")
        if not isinstance(query, str) or not query:
            raise ValueError(f"{source_ref}: rerank query must be non-empty text")
        if (
            not isinstance(documents, list)
            or not documents
            or not all(isinstance(item, str) and item for item in documents)
        ):
            raise ValueError(f"{source_ref}: rerank documents must be a text list")
        return canonical_record(
            batch,
            index,
            row,
            RerankInput(query, tuple(documents)),
            InputKind.RERANK,
        )


PLUGIN = OpenAIRerankDatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "OpenAIRerankDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
