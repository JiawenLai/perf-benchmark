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

_TEXT_META = ("library", "perturbation_type")
_INT_META = ("library_problem_id", "test_case_cnt", "perturbation_origin_id")


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="ds1000", extra=("split",))
    if parsed.get("split", "test") != "test":
        raise ValueError("ds1000 split must be test")
    parsed["split"] = "test"
    return parsed


@register_plugin(
    stage="normalization",
    name="ds1000",
    description="Normalize DS-1000 prompts to one user message and record the reference code",
    settings_parser=parse_settings,
)
class DS1000Normalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        prompt = required_text(record, "prompt")
        code = required_text(record, "reference_code")
        meta = record.get("metadata")
        if not isinstance(meta, Mapping):
            raise TypeError("metadata must be an object")
        problem_id = meta.get("problem_id")
        if isinstance(problem_id, bool) or not isinstance(problem_id, int):
            raise ValueError("metadata.problem_id must be an integer")
        # code_context is the unit-test harness. It is not part of the outbound prompt.
        context = record.get("code_context")
        if context is not None and not isinstance(context, str):
            raise TypeError("code_context must be text")
        identifier = f"ds1000-{problem_id}"
        metadata: dict[str, Any] = {
            "dataset": "ds1000",
            "split": "test",
            "license": "cc-by-sa-4.0",
        }
        for name in _TEXT_META:
            value = meta.get(name)
            if value is None:
                continue
            if not isinstance(value, str) or not value:
                raise ValueError(f"metadata.{name} must be non-empty text")
            metadata[name] = value
        for name in _INT_META:
            value = meta.get(name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"metadata.{name} must be an integer")
            metadata[name] = value
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(code),
            recorded_response={"role": "assistant", "content": code},
            metadata=metadata,
        )


__all__ = ["DS1000Normalization"]
