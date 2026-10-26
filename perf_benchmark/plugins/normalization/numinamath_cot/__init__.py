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

_SPLITS = frozenset({"test", "train"})


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="numinamath_cot",
        extra=("split", "max_rows", "source"),
    )
    split = parsed.get("split", "test")
    if not isinstance(split, str) or split not in _SPLITS:
        raise ValueError("numinamath_cot split must be test or train")
    parsed["split"] = split
    parsed["max_rows"] = _max_rows(parsed.get("max_rows"), required=split == "train")
    source = parsed.get("source")
    if source is not None and (not isinstance(source, str) or not source):
        raise ValueError("numinamath_cot source must be non-empty text")
    return parsed


def _max_rows(value: object, *, required: bool) -> int | None:
    if value is None:
        if required:
            raise ValueError("numinamath_cot train requires max_rows")
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("numinamath_cot max_rows must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="numinamath_cot",
    description="Normalize NuminaMath-CoT problems to one user message and record the solution",
    settings_parser=parse_settings,
)
class NuminaMathCoTNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        source = _source(record.get("source"))
        wanted = self.settings.get("source")
        if wanted is not None and source != wanted:
            return
        # messages repeats problem/solution as chat. First knife does not read it.
        problem = required_text(record, "problem")
        solution = required_text(record, "solution")
        prompt = (
            f"{problem}\nPlease reason step by step, and put your final answer "
            "within \\boxed{}."
        )
        identifier = f"numinamath_cot/{self.settings['split']}/{source_order}"
        metadata: dict[str, Any] = {
            "dataset": "numinamath_cot",
            "split": self.settings["split"],
            "license": "apache-2.0",
        }
        if source is not None:
            metadata["source"] = source
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(solution),
            recorded_response={"role": "assistant", "content": solution},
            metadata=metadata,
        )


def _source(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError("source must be non-empty text")
    return value


__all__ = ["NuminaMathCoTNormalization"]
