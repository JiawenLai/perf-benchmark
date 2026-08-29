"""loogle Dataset Plugin."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.plugins.dataset.contract import ConversationDatasetPlugin, nonempty_text


class LoogleDatasetPlugin(ConversationDatasetPlugin):
    profile = "loogle"
    unit_kinds = ("independent", "session")
    live_text_continuation = True

    def conversation_pairs(
        self, row: Mapping[str, Any], source_ref: str
    ) -> tuple[tuple[str, str | None], ...]:
        document = nonempty_text(row.get("input"), "loogle input")
        values = row.get("qa_pairs")
        if values in (None, "none", []):
            return ((f"Input: {document} Question: Please summarize the input", document[:1024]),)
        if not isinstance(values, list) or not values:
            raise ValueError(f"{source_ref}: loogle qa_pairs must be a non-empty array")
        pairs = []
        for index, item in enumerate(values):
            if not isinstance(item, Mapping):
                raise ValueError(f"{source_ref}: loogle QA pair must be an object")
            question = nonempty_text(item.get("Q"), "loogle question")
            answer = nonempty_text(item.get("A"), "loogle answer")
            prompt = f"Input: {document} Question: {question}" if index == 0 else question
            pairs.append((prompt, answer))
        return tuple(pairs)


PLUGIN = LoogleDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["LoogleDatasetPlugin", "DESCRIPTOR", "PLUGIN", "PROFILE_DEFINITION", "register"]
