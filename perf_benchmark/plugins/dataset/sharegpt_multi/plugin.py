"""sharegpt-multi Dataset Plugin."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.datasets.recipes.common import conversation_pairs
from perf_benchmark.plugins.dataset.contract import ConversationDatasetPlugin


class SharegptMultiDatasetPlugin(ConversationDatasetPlugin):
    profile = "sharegpt-multi"
    unit_kinds = ("independent", "session")
    live_text_continuation = True

    def conversation_pairs(
        self, row: Mapping[str, Any], source_ref: str
    ) -> tuple[tuple[str, str | None], ...]:
        del source_ref
        return tuple(conversation_pairs(row, require_complete=True))


PLUGIN = SharegptMultiDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SharegptMultiDatasetPlugin",
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
