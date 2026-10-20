from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="hotpot_qa",
        extra=("config", "split", "max_context_chars"),
    )
    if parsed.get("config") != "distractor":
        raise ValueError("hotpot_qa config must be distractor")
    if parsed.get("split") != "validation":
        raise ValueError("hotpot_qa split must be validation")
    max_chars = parsed.get("max_context_chars")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError("hotpot_qa max_context_chars must be positive")
    return parsed


@register_plugin(
    stage="normalization",
    name="hotpot_qa",
    description="Normalize HotpotQA distractor questions with truncated context",
    settings_parser=parse_settings,
)
class HotpotQANormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        question = required_text(record, "question")
        answer = required_text(record, "answer")
        identifier = required_text(record, "id")
        context = _context_text(record.get("context"))
        limit = self.settings["max_context_chars"]
        truncated = len(context) > limit
        prompt = f"{context[:limit]}\n\nQuestion: {question}"
        metadata: dict[str, Any] = {
            "dataset": "hotpot_qa",
            "config": "distractor",
            "split": "validation",
            "truncated": truncated,
            "original_context_chars": len(context),
        }
        for name in ("type", "level"):
            value = record.get(name)
            if value is None:
                continue
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be non-empty text")
            metadata[name] = value
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            metadata=metadata,
        )


def _context_text(context: object) -> str:
    if not isinstance(context, list) or not context:
        raise ValueError("context must be a non-empty list")
    blocks = []
    for block in context:
        if not isinstance(block, Mapping):
            raise TypeError("context entries must be objects")
        title = required_text(block, "title")
        sentences = block.get("sentences")
        if (
            not isinstance(sentences, list)
            or not sentences
            or not all(isinstance(item, str) and item for item in sentences)
        ):
            raise ValueError("context sentences must be non-empty text")
        blocks.append(f"{title}\n{' '.join(sentences)}")
    return "\n\n".join(blocks)


__all__ = ["HotpotQANormalization"]
