from collections.abc import Mapping
from datetime import date, datetime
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
        plugin="multihop_rag",
        extra=("config", "max_evidence_chars"),
    )
    if parsed.get("config") != "MultiHopRAG":
        raise ValueError("multihop_rag config must be MultiHopRAG")
    limit = parsed.get("max_evidence_chars")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("multihop_rag max_evidence_chars must be a positive integer")
    return parsed


@register_plugin(
    stage="normalization",
    name="multihop_rag",
    description="Normalize MultiHop-RAG queries with truncated evidence and no tools",
    settings_parser=parse_settings,
)
class MultiHopRAGNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        query = required_text(record, "query")
        answer = required_text(record, "answer")
        question_type = required_text(record, "question_type")
        evidence, original, truncated = _evidence(
            record.get("evidence_list"),
            self.settings["max_evidence_chars"],
        )
        prompt = f"{evidence}\n\nQuestion: {query}" if evidence else query
        identifier = f"multihop_rag-{source_order}"
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            metadata={
                "dataset": "multihop_rag",
                "config": "MultiHopRAG",
                "question_type": question_type,
                "truncated": truncated,
                "original_evidence_chars": original,
            },
        )


def _evidence(value: object, limit: int) -> tuple[str, int, bool]:
    if value is None:
        value = []
    if not isinstance(value, list):
        raise TypeError("evidence_list must be a list")
    blocks = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, Mapping):
            raise TypeError("evidence_list entries must be objects")
        title = _optional_text(item, "title") or "untitled"
        lines = [f"[{index}] {title}"]
        meta = [
            part
            for part in (
                _optional_text(item, "source"),
                _optional_text(item, "published_at"),
                _optional_text(item, "author"),
            )
            if part
        ]
        if meta:
            lines.append(" | ".join(meta))
        fact = _optional_text(item, "fact")
        if fact:
            lines.append(fact)
        blocks.append("\n".join(lines))
    text = "\n\n".join(blocks)
    return text[:limit], len(text), len(text) > limit


def _optional_text(record: Mapping[str, Any], name: str) -> str | None:
    value = record.get(name)
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    return value or None


__all__ = ["MultiHopRAGNormalization"]
