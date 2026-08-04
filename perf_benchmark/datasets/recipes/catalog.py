# The explicit recipe registry.

from types import MappingProxyType

from .common import conversation, openqa
from .spec import MappedDatasetSpec, MappedRecord
from .support import boxed_prompt, optional_text, text


def _gsm8k(row):
    return MappedRecord(
        boxed_prompt(text(row, "question")), optional_text(row.get("answer"))
    )


def _humaneval(row):
    prompt = text(row, "prompt")
    return MappedRecord(
        "Write a solution to the following problem and make sure that it passes "
        f"the tests:\n```python\n{prompt}\n```",
        optional_text(row.get("canonical_solution")),
    )


def _longbench(row):
    return MappedRecord(text(row, "question"))


def _mbpp(row):
    prompt = row.get("prompt") or row.get("text")
    if not isinstance(prompt, str) or not prompt:
        raise ValueError("missing prompt or text")
    return MappedRecord(prompt, optional_text(row.get("code")))


def _math500(row):
    return MappedRecord(
        boxed_prompt(text(row, "problem")), optional_text(row.get("solution"))
    )

DATASET_RECIPES = MappingProxyType(
    {
        "alpaca": MappedDatasetSpec("alpaca", conversation),
        "gsm8k": MappedDatasetSpec("gsm8k", _gsm8k),
        "humaneval": MappedDatasetSpec("humaneval", _humaneval),
        "longbench_v1": MappedDatasetSpec("longbench_v1", _longbench),
        "mbpp": MappedDatasetSpec("mbpp", _mbpp),
        "math500": MappedDatasetSpec("math500", _math500),
        "openqa": MappedDatasetSpec("openqa", openqa),
        "sharegpt-single": MappedDatasetSpec("sharegpt-single", conversation),
    }
)
