import hashlib
from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    optional_text,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="aimo_validation_aime",
        extra=("split", "max_rows"),
    )
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("aimo_validation_aime split must be train")
    parsed["split"] = split
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "aimo_validation_aime max_rows")
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="aimo_validation_aime",
    description="Normalize AIMO validation AIME problems to one user message and record the answer",
    settings_parser=parse_settings,
)
class AIMOValidationAIMENormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        # problem is the only outbound text. answer and solution stay recorded.
        # This plugin does not solve the contest problem.
        problem = required_text(record, "problem")
        answer = required_text(record, "answer")
        solution = required_text(record, "solution")
        recorded = f"{solution}\n\nAnswer: {answer}"
        identifier = f"aimo_validation_aime/{self.settings['split']}/{_row_key(record, problem)}"
        metadata: dict[str, Any] = {
            "dataset": "aimo_validation_aime",
            "split": self.settings["split"],
            "license": "apache-2.0",
        }
        url = optional_text(record, "url")
        if url is not None:
            metadata["url"] = url
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": problem}]},
            token_texts(problem),
            token_texts(recorded),
            recorded_response={"role": "assistant", "content": recorded},
            metadata=metadata,
        )


def _row_key(record: Mapping[str, Any], problem: str) -> str:
    """Prefer the Hub id. A missing id falls back to a hash of problem."""
    value = record.get("id")
    if value is None or value == "":
        return hashlib.sha256(problem.encode()).hexdigest()
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TypeError("id must be a non-negative integer")
    return str(value)


__all__ = ["AIMOValidationAIMENormalization"]
