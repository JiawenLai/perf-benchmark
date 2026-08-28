"""mt-bench Dataset Plugin."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.plugins.dataset.contract import ConversationDatasetPlugin, nonempty_text


class MtBenchDatasetPlugin(ConversationDatasetPlugin):
    profile = "mt-bench"
    unit_kinds = ("session",)
    accumulate_history = False

    def conversation_pairs(
        self, row: Mapping[str, Any], source_ref: str
    ) -> tuple[tuple[str, str | None], ...]:
        turns = row.get("turns")
        if not isinstance(turns, list) or not turns:
            raise ValueError(f"{source_ref}: mt-bench turns must not be empty")
        return tuple((nonempty_text(item, "mt-bench turn"), None) for item in turns)


PLUGIN = MtBenchDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["MtBenchDatasetPlugin", "DESCRIPTOR", "PLUGIN", "PROFILE_DEFINITION", "register"]
