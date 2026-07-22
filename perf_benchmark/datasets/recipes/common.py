"""Reusable mappings shared by closely related source formats."""

from collections.abc import Mapping

from perf_benchmark.datasets.recipes.spec import MappedRecord
from perf_benchmark.datasets.recipes.support import integer, optional_text, text, turn_text


def conversation(row: Mapping[str, object]) -> MappedRecord:
    turns = row.get("conversations")
    if not isinstance(turns, list) or len(turns) < 2:
        raise ValueError("conversations must contain a user/assistant pair")
    return MappedRecord(turn_text(turns[0]), turn_text(turns[1]))


def spreadsheet_prompt(row: Mapping[str, object]) -> MappedRecord:
    return MappedRecord(text(row, "消息内容"), output_tokens=integer(row.get("Completion")))


def openqa(row: Mapping[str, object]) -> MappedRecord:
    answers = row.get("chatgpt_answers") or row.get("human_answers") or []
    answer = answers[0] if isinstance(answers, list) and answers else None
    return MappedRecord(text(row, "question"), optional_text(answer))
