# The explicit recipe registry.

from types import MappingProxyType

from .common import conversation, openqa
from .spec import MappedDatasetSpec, MappedRecord
from .support import boxed_prompt, optional_text, text


def _longalpaca(row):
    instruction, context = text(row, "instruction"), row.get("input")
    prompt = instruction if not isinstance(context, str) or not context else f"{instruction}\n{context}"
    return MappedRecord(prompt, optional_text(row.get("output")))


def _mbpp(row):
    prompt = row.get("prompt") or row.get("text")
    if not isinstance(prompt, str) or not prompt:
        raise ValueError("missing prompt or text")
    return MappedRecord(prompt, optional_text(row.get("code")))


def _humaneval(row):
    prompt = text(row, "prompt")
    return MappedRecord(
        "Write a solution to the following problem and make sure that it passes "
        f"the tests:\n```python\n{prompt}\n```",
        optional_text(row.get("canonical_solution")),
    )

DATASET_RECIPES = MappingProxyType(
    {
        "alpaca": MappedDatasetSpec("alpaca", conversation),
        "gsm8k": MappedDatasetSpec(
            "gsm8k",
            lambda row: MappedRecord(
                boxed_prompt(text(row, "question")), optional_text(row.get("answer"))
            ),
        ),
        "humaneval": MappedDatasetSpec("humaneval", _humaneval),
        "longalpaca": MappedDatasetSpec("longalpaca", _longalpaca),
        "longbench_v1": MappedDatasetSpec(
            "longbench_v1", lambda row: MappedRecord(text(row, "question"))
        ),
        "mbpp": MappedDatasetSpec("mbpp", _mbpp),
        "math500": MappedDatasetSpec(
            "math500",
            lambda row: MappedRecord(
                boxed_prompt(text(row, "problem")), optional_text(row.get("solution"))
            ),
        ),
        "openqa": MappedDatasetSpec("openqa", openqa),
        "sharegpt-single": MappedDatasetSpec("sharegpt-single", conversation),
    }
)
