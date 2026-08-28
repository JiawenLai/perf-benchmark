"""openai-completions Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.core.models import CompletionInput
from perf_benchmark.datasets.preparation import CanonicalInputKind, CanonicalWorkloadRecord
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch
from perf_benchmark.plugins.dataset.contract import IndependentDatasetPlugin
from perf_benchmark.plugins.dataset.independent_support import (
    canonical_record,
    optional_non_negative_int,
    source_row,
)


class OpenAICompletionsDatasetPlugin(IndependentDatasetPlugin):
    profile = "openai-completions"
    input_kind = CanonicalInputKind.COMPLETION

    def normalize_row(
        self, batch: ProfileInputBatch, index: int
    ) -> CanonicalWorkloadRecord:
        source_ref, row, body = source_row(batch, index)
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            raise ValueError(f"{source_ref}: prompt must be non-empty text")
        return canonical_record(
            batch,
            index,
            row,
            CompletionInput(prompt),
            CanonicalInputKind.COMPLETION,
            requested_output_limit=optional_non_negative_int(
                body.get("max_tokens"), source_ref
            ),
        )


PLUGIN = OpenAICompletionsDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "OpenAICompletionsDatasetPlugin",
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
