from __future__ import annotations

import hashlib
import json
from types import MappingProxyType
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.readers import RawRecord

@dataclass(frozen=True, slots=True)
class MappedRecord:
    prompt: str
    answer: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    source_request_id: str | None = None
@dataclass(frozen=True, slots=True)
class MappedDatasetSpec:
    name: str
    map_record: Callable[[Mapping[str, Any]], MappedRecord]


class MappedDatasetNormalizer:
    version = "1"

    def __init__(self, spec: MappedDatasetSpec, *, token_counter=None) -> None:
        self.spec = spec
        self.token_counter = token_counter
        counter_id = (
            ""
            if token_counter is None
            else f":{token_counter.name}:{token_counter.version}"
        )
        self.name = f"mapped-chat:{spec.name}{counter_id}"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        if isinstance(row.get("prompt"), str) and "input_len" in row:
            mapped = MappedRecord(row["prompt"])
        else:
            mapped = self.spec.map_record(row)
        input_tokens = _integer(row.get("input_len"))
        output_tokens = _integer(row.get("output_len"))
        if input_tokens is None:
            input_tokens = mapped.input_tokens
        if output_tokens is None:
            output_tokens = mapped.output_tokens
        if self.token_counter is not None:
            if input_tokens is None:
                input_tokens = self.token_counter.count(mapped.prompt)
            if output_tokens is None and mapped.answer is not None:
                output_tokens = self.token_counter.count(mapped.answer)
        request_id = row.get("id", row.get("task_id"))
        if request_id in (None, ""):
            request_id = mapped.source_request_id
        return NormalizedRequest(
            source_request_id=(
                _stable_id(raw.source_ref)
                if request_id in (None, "")
                else str(request_id)
            ),
            input=ChatInput((Message("user", mapped.prompt),)),
            user_key=None,
            conversation_key=None,
            created_at=None,
            completed_at=None,
            stable_sequence=None,
            expected_input_tokens=input_tokens,
            expected_output_tokens=output_tokens,
            metadata={
                "source_ref": raw.source_ref,
                "recipe": self.spec.name,
                "answer_chars": len(mapped.answer) if mapped.answer is not None else None,
            },
        )


def _conversation(row: Mapping[str, Any]) -> MappedRecord:
    turns = row.get("conversations")
    if not isinstance(turns, list) or len(turns) < 2:
        raise ValueError("conversations must contain a user/assistant pair")
    return MappedRecord(_turn_text(turns[0]), _turn_text(turns[1]))


def _gsm8k(row: Mapping[str, Any]) -> MappedRecord:
    return MappedRecord(
        _boxed_prompt(_text(row, "question")), _optional_text(row.get("answer"))
    )


def _humaneval(row: Mapping[str, Any]) -> MappedRecord:
    prompt = _text(row, "prompt")
    return MappedRecord(
        "Write a solution to the following problem and make sure that it passes "
        f"the tests:\n```python\n{prompt}\n```",
        _optional_text(row.get("canonical_solution")),
    )


def _mbpp(row: Mapping[str, Any]) -> MappedRecord:
    prompt = row.get("prompt") or row.get("text")
    if not isinstance(prompt, str) or not prompt:
        raise ValueError("missing prompt or text")
    return MappedRecord(prompt, _optional_text(row.get("code")))


def _math500(row: Mapping[str, Any]) -> MappedRecord:
    return MappedRecord(
        _boxed_prompt(_text(row, "problem")), _optional_text(row.get("solution"))
    )


def _openqa(row: Mapping[str, Any]) -> MappedRecord:
    answers = row.get("chatgpt_answers") or row.get("human_answers") or []
    answer = answers[0] if isinstance(answers, list) and answers else None
    return MappedRecord(_text(row, "question"), _optional_text(answer))


def _longbench(row: Mapping[str, Any]) -> MappedRecord:
    return MappedRecord(_text(row, "question"))


def _spreadsheet_prompt(row: Mapping[str, Any]) -> MappedRecord:
    return MappedRecord(
        _text(row, "消息内容"), output_tokens=_integer(row.get("Completion"))
    )


def _code_review(row: Mapping[str, Any]) -> MappedRecord:
    process = _mapping(row.get("process_data"), field="process_data")
    prompts = process.get("prompts")
    if not isinstance(prompts, list) or not prompts:
        raise ValueError("process_data.prompts must not be empty")
    first_prompt = prompts[0]
    if not isinstance(first_prompt, Mapping):
        raise ValueError("process_data.prompts[0] must be an object")
    outputs = _mapping(row.get("outputs"), field="outputs")
    usage = outputs.get("usage")
    if not isinstance(usage, Mapping):
        raise ValueError("outputs.usage must be an object")
    return MappedRecord(
        _text(first_prompt, "text"),
        _optional_text(outputs.get("text")),
        _integer(usage.get("prompt_tokens")),
        _integer(usage.get("completion_tokens")),
    )


def _jsonkv(row: Mapping[str, Any]) -> MappedRecord:
    return MappedRecord(
        _text(row, "value"), source_request_id=_text(row, "key")
    )


def _filtered(row: Mapping[str, Any]) -> MappedRecord:
    return MappedRecord(_text(row, "value"), input_tokens=int(_text(row, "key")))


def _boxed_prompt(value: str) -> str:
    return (
        f"{value}\nPlease reason step by step, and put your final answer within "
        "\\boxed{}."
    )


def _turn_text(value: object) -> str:
    if not isinstance(value, Mapping):
        raise ValueError("conversation turn must be an object")
    text = value.get("value", value.get("content"))
    if not isinstance(text, str) or not text:
        raise ValueError("conversation turn is missing text")
    return text


def _text(row: Mapping[str, Any], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"missing {field}")
    return value


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _mapping(value: object, *, field: str) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as error:
            raise ValueError(f"{field} must contain valid JSON") from error
        if isinstance(parsed, Mapping):
            return parsed
    raise ValueError(f"{field} must be an object or encoded object")


def _integer(value: object) -> int | None:
    return None if value is None else int(value)


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()[:24]


DATASET_RECIPES = MappingProxyType({
    "alpaca": MappedDatasetSpec("alpaca", _conversation),
    "code-review": MappedDatasetSpec("code-review", _code_review),
    "filtered": MappedDatasetSpec("filtered", _filtered),
    "gsm8k": MappedDatasetSpec("gsm8k", _gsm8k),
    "humaneval": MappedDatasetSpec("humaneval", _humaneval),
    "jsonkv": MappedDatasetSpec("jsonkv", _jsonkv),
    "longbench_v1": MappedDatasetSpec("longbench_v1", _longbench),
    "mbpp": MappedDatasetSpec("mbpp", _mbpp),
    "math500": MappedDatasetSpec("math500", _math500),
    "mediway": MappedDatasetSpec("mediway", _spreadsheet_prompt),
    "openqa": MappedDatasetSpec("openqa", _openqa),
    "sale-agent": MappedDatasetSpec("sale-agent", _spreadsheet_prompt),
    "sharegpt-single": MappedDatasetSpec("sharegpt-single", _conversation),
    "sznsh": MappedDatasetSpec("sznsh", _spreadsheet_prompt),
})
