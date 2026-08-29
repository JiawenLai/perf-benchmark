# Reusable mappings shared by closely related source formats.

from collections.abc import Mapping

from perf_benchmark.datasets.recipes.support import text, turn_text


def conversation_pairs(
    row: Mapping[str, object], require_complete: bool = False
) -> list[tuple[str, str]]:
    turns = row.get("conversations") or row.get("conversation")
    if isinstance(turns, list) and turns and isinstance(turns[0], Mapping) and "human" in turns[0]:
        return [(text(turn, "human"), text(turn, "assistant")) for turn in turns]
    if not isinstance(turns, list) or len(turns) < 2 or require_complete and len(turns) % 2:
        raise ValueError("conversations must contain complete pairs")
    return [(turn_text(left), turn_text(right)) for left, right in zip(turns[::2], turns[1::2])]
