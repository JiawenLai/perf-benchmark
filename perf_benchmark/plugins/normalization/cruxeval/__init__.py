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

_MODES = frozenset({"predict_output", "predict_input"})
_OUTPUT_TASK = (
    "You are given a Python function and an assertion containing an input to the function. "
    "Complete the assertion with a literal (no unsimplified expressions, no function calls) "
    "containing the output when executing the provided code on the given input, "
    "even if the function is incorrect or incomplete. Do not execute the code."
)
_INPUT_TASK = (
    "You will be given a function f and an output in the form f(??) == output. "
    "Find any input such that executing f on the input leads to the given output. "
    "There may be multiple answers, but you should only output one. Do not execute the code."
)


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="cruxeval",
        extra=("split", "mode", "max_rows"),
    )
    split = parsed.get("split", "test")
    if not isinstance(split, str) or split != "test":
        raise ValueError("cruxeval split must be test")
    mode = parsed.get("mode", "predict_output")
    if not isinstance(mode, str) or mode not in _MODES:
        raise ValueError("cruxeval mode must be predict_output or predict_input")
    parsed["split"] = split
    parsed["mode"] = mode
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "cruxeval max_rows")
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="cruxeval",
    description="Normalize CRUXEval code into an input or output prediction prompt",
    settings_parser=parse_settings,
)
class CRUXEvalNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        # code, input, and output are text. input/output stay stringified Python
        # literals. This plugin never parses or executes them.
        code = required_text(record, "code")
        program_input = required_text(record, "input")
        program_output = required_text(record, "output")
        sample_id = required_text(record, "id")
        mode = self.settings["mode"]
        if mode == "predict_output":
            prompt = _prompt(_OUTPUT_TASK, code, "assert f(" + program_input + ") == ??")
            gold = program_output
        else:
            prompt = _prompt(_INPUT_TASK, code, "assert f(??) == " + program_output)
            gold = program_input
        identifier = f"cruxeval/test/{sample_id}"
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(gold),
            recorded_response={"role": "assistant", "content": gold},
            metadata={
                "dataset": "cruxeval",
                "split": self.settings["split"],
                "mode": mode,
                "license": "mit",
                "id": sample_id,
            },
        )


def _prompt(task: str, code: str, assertion: str) -> str:
    return task + "\n\n[PYTHON]\n" + code + "\n" + assertion + "\n[/PYTHON]"


__all__ = ["CRUXEvalNormalization"]
