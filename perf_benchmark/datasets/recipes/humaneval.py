from collections.abc import Mapping

from .spec import MappedRecord
from .support import optional_text, text


def map_record(row: Mapping[str, object]) -> MappedRecord:
    prompt = text(row, "prompt")
    return MappedRecord(
        "Write a solution to the following problem and make sure that it passes "
        f"the tests:\n```python\n{prompt}\n```",
        optional_text(row.get("canonical_solution")),
    )
